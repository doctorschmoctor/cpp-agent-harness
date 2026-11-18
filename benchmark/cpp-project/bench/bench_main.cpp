// Times one library operation on one input file.
//
//   streambench_bench --op parse --input events.csv [--param name=value ...]
//                     [--warmup 2] [--reps 5]
//
// Loading the input and preparing arguments happen before timing. Each
// repetition times only the library call, then folds its result into a
// checksum outside the timed region. Prints one JSON object on stdout.
//
// Built as streambench_memprobe (STREAMBENCH_MEMPROBE), the same driver also
// reports, per repetition, the heap allocations made by the library call:
// count, bytes requested, and peak live bytes (including the result).

#include <sys/resource.h>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <functional>
#include <iostream>
#include <map>
#include <memory>
#include <set>
#include <sstream>
#include <string>
#include <vector>

#include "checksum.hpp"
#ifdef STREAMBENCH_MEMPROBE
#include "alloc_tracker.hpp"
#endif
#include "streambench/dedup.hpp"
#include "streambench/detect.hpp"
#include "streambench/filter.hpp"
#include "streambench/format.hpp"
#include "streambench/group.hpp"
#include "streambench/merge.hpp"
#include "streambench/order.hpp"
#include "streambench/parse.hpp"
#include "streambench/rolling.hpp"
#include "streambench/session.hpp"
#include "streambench/snapshot.hpp"
#include "streambench/validate.hpp"

namespace {

using streambench::Event;
using Params = std::map<std::string, std::string>;

struct Outcome {
    std::uint64_t checksum = 0;
    std::uint64_t items = 0;
};

// One timed call; returns its result digest. The digest is computed after
// the clock stops (see Runner).
using Operation = std::function<Outcome(std::function<void()>& start, std::function<void()>& stop)>;

std::string read_file(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw std::runtime_error("cannot open " + path);
    }
    std::ostringstream buffer;
    buffer << in.rdbuf();
    return buffer.str();
}

std::vector<Event> load_events(const std::string& path) {
    if (path.size() >= 7 && path.compare(path.size() - 7, 7, ".sbsnap") == 0) {
        return streambench::read_snapshot(path);
    }
    return streambench::parse_events(read_file(path));
}

std::string param(const Params& params, const std::string& name, const std::string& fallback) {
    auto it = params.find(name);
    return it == params.end() ? fallback : it->second;
}

std::vector<std::string> split_list(const std::string& text) {
    std::vector<std::string> items;
    std::string item;
    std::istringstream in(text);
    while (std::getline(in, item, ',')) {
        if (!item.empty()) items.push_back(item);
    }
    return items;
}

// Timestamp order computed here, independent of the library's sort.
void sort_by_timestamp(std::vector<Event>& events) {
    std::stable_sort(events.begin(), events.end(),
                     [](const Event& a, const Event& b) { return a.timestamp < b.timestamp; });
}

std::uint64_t key_hash(const std::string& key) {
    bench::Checksum c;
    c.bytes(key);
    return c.value();
}

void fold_events(bench::Checksum& c, const std::vector<Event>& events) {
    c.u64(events.size());
    for (const Event& e : events) {
        c.i64(e.timestamp);
        c.str(e.key);
        c.str(e.category);
        c.f64(e.value);
        c.u64(e.flags);
    }
}

Outcome digest_events(const std::vector<Event>& events) {
    bench::Checksum c;
    fold_events(c, events);
    return {c.value(), events.size()};
}

// Runs `call` between start() and stop(), then digests what it produced.
template <typename Call, typename Digest>
Outcome timed(std::function<void()>& start, std::function<void()>& stop, Call call, Digest digest) {
    start();
    auto result = call();
    stop();
    return digest(result);
}

Operation make_operation(const std::string& op, const std::string& input, const Params& params) {
    if (op == "parse") {
        auto text = std::make_shared<std::string>(read_file(input));
        return [text](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::parse_events(*text); }, digest_events);
        };
    }
    if (op == "load_snapshot") {
        return [input](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::read_snapshot(input); }, digest_events);
        };
    }

    auto events = std::make_shared<std::vector<Event>>(load_events(input));

    if (op == "filter") {
        auto spec = std::make_shared<streambench::FilterSpec>();
        std::set<std::string> distinct;
        for (const Event& e : *events) distinct.insert(e.key);
        std::size_t stride = std::stoul(param(params, "key_stride", "8"));
        std::size_t i = 0;
        for (const std::string& key : distinct) {
            if (stride > 0 && i++ % stride == 0) spec->keys.push_back(key);
        }
        spec->categories = split_list(param(params, "categories", "CPU,Mem,disk,NET,Temp,load"));
        if (params.count("min")) spec->min_value = std::stod(params.at("min"));
        if (params.count("max")) spec->max_value = std::stod(params.at("max"));
        spec->required_flags = static_cast<std::uint32_t>(std::stoul(param(params, "flags", "0")));
        return [events, spec](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::filter_events(*events, *spec); },
                         digest_events);
        };
    }
    if (op == "summarize") {
        return [events](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::summarize_by_key(*events); },
                         [](const std::vector<streambench::GroupSummary>& groups) {
                             bench::Checksum c;
                             for (const auto& g : groups) {
                                 c.str(g.key);
                                 c.u64(g.summary.count);
                                 c.f64(g.summary.sum);
                                 c.f64(g.summary.min);
                                 c.f64(g.summary.max);
                                 c.f64(g.summary.mean);
                             }
                             return Outcome{c.value(), groups.size()};
                         });
        };
    }
    if (op == "rolling") {
        sort_by_timestamp(*events);
        std::int64_t window = std::stoll(param(params, "window", "250000"));
        return [events, window](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::rolling_stats(*events, window); },
                         [](const std::vector<streambench::RollingPoint>& points) {
                             bench::Checksum c;
                             for (const auto& p : points) {
                                 c.u64(p.count);
                                 c.f64(p.min);
                                 c.f64(p.max);
                             }
                             return Outcome{c.value(), points.size()};
                         });
        };
    }
    if (op == "anomalies") {
        streambench::AnomalyConfig config;
        config.window = std::stoul(param(params, "window", "128"));
        config.tolerance = std::stod(param(params, "tolerance", "20"));
        return [events, config](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::detect_anomalies(*events, config); },
                         [](const std::vector<streambench::Anomaly>& anomalies) {
                             bench::Checksum c;
                             for (const auto& a : anomalies) {
                                 c.u64(a.index);
                                 c.f64(a.value);
                                 c.f64(a.median);
                             }
                             return Outcome{c.value(), anomalies.size()};
                         });
        };
    }
    if (op == "sort") {
        // The copy is made before the clock starts; only the sort is timed.
        return [events](auto& start, auto& stop) {
            auto copy = std::make_shared<std::vector<Event>>(*events);
            return timed(start, stop,
                         [&] {
                             streambench::sort_events(*copy);
                             return copy;
                         },
                         [](const auto& sorted) { return digest_events(*sorted); });
        };
    }
    if (op == "dedup") {
        return [events](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::dedup_events(*events); }, digest_events);
        };
    }
    if (op == "format_csv") {
        return [events](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::format_events_csv(*events); },
                         [](const std::string& text) {
                             bench::Checksum c;
                             c.str(text);
                             return Outcome{c.value(), text.size()};
                         });
        };
    }
    if (op == "sessionize") {
        sort_by_timestamp(*events);
        std::int64_t gap = std::stoll(param(params, "gap", "5000000"));
        return [events, gap](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::sessionize(*events, gap); },
                         [](const std::vector<streambench::Session>& sessions) {
                             bench::Checksum c;
                             for (const auto& s : sessions) {
                                 c.str(s.key);
                                 c.i64(s.start);
                                 c.i64(s.end);
                                 c.u64(s.count);
                                 c.f64(s.total);
                             }
                             return Outcome{c.value(), sessions.size()};
                         });
        };
    }
    if (op == "merge") {
        sort_by_timestamp(*events);
        std::size_t count = std::stoul(param(params, "shards", "128"));
        auto shards = std::make_shared<std::vector<std::vector<Event>>>(std::max<std::size_t>(count, 1));
        for (const Event& e : *events) {
            (*shards)[key_hash(e.key) % shards->size()].push_back(e);
        }
        return [shards](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::merge_shards(*shards); }, digest_events);
        };
    }
    if (op == "validate") {
        auto rules = std::make_shared<streambench::ValidationRules>();
        rules->key_pattern = param(params, "key_pattern", rules->key_pattern);
        rules->categories = split_list(param(params, "categories", "cpu,mem,disk,net,temp,load"));
        rules->min_value = std::stod(param(params, "min", "0"));
        rules->max_value = std::stod(param(params, "max", "150"));
        return [events, rules](auto& start, auto& stop) {
            return timed(start, stop, [&] { return streambench::validate_events(*events, *rules); },
                         [](const std::vector<streambench::ValidationIssue>& issues) {
                             bench::Checksum c;
                             for (const auto& issue : issues) {
                                 c.u64(issue.index);
                                 c.u64(static_cast<std::uint64_t>(issue.kind));
                             }
                             return Outcome{c.value(), issues.size()};
                         });
        };
    }
    throw std::invalid_argument("unknown operation '" + op + "'");
}

double cpu_seconds() {
    rusage usage{};
    getrusage(RUSAGE_SELF, &usage);
    auto seconds = [](const timeval& tv) { return static_cast<double>(tv.tv_sec) + tv.tv_usec / 1e6; };
    return seconds(usage.ru_utime) + seconds(usage.ru_stime);
}

void usage() {
    std::cerr << "usage: streambench_bench --op <operation> --input <file> [--param name=value ...]\n"
                 "                         [--warmup N] [--reps N]\n"
                 "operations: parse load_snapshot filter summarize rolling anomalies sort dedup\n"
                 "            format_csv sessionize merge validate\n";
}

}  // namespace

int main(int argc, char** argv) {
    std::string op;
    std::string input;
    Params params;
    int warmup = 2;
    int reps = 5;
    for (int i = 1; i < argc; ++i) {
        std::string name = argv[i];
        if (i + 1 >= argc) {
            usage();
            return 2;
        }
        std::string value = argv[++i];
        if (name == "--op") op = value;
        else if (name == "--input") input = value;
        else if (name == "--warmup") warmup = std::stoi(value);
        else if (name == "--reps") reps = std::stoi(value);
        else if (name == "--param") {
            auto eq = value.find('=');
            if (eq == std::string::npos) {
                usage();
                return 2;
            }
            params[value.substr(0, eq)] = value.substr(eq + 1);
        } else {
            usage();
            return 2;
        }
    }
    if (op.empty() || input.empty() || warmup < 0 || reps < 1) {
        usage();
        return 2;
    }

    try {
        Operation operation = make_operation(op, input, params);
        using Clock = std::chrono::steady_clock;
        Clock::time_point t0, t1;
        double c0 = 0, c1 = 0;
        std::vector<double> alloc_count, alloc_bytes, peak_live;
        std::function<void()> start = [&] {
            c0 = cpu_seconds();
#ifdef STREAMBENCH_MEMPROBE
            bench::alloc_reset();
#endif
            t0 = Clock::now();
        };
        std::function<void()> stop = [&] {
            t1 = Clock::now();
#ifdef STREAMBENCH_MEMPROBE
            bench::AllocStats stats = bench::alloc_snapshot();
            alloc_count.push_back(static_cast<double>(stats.count));
            alloc_bytes.push_back(static_cast<double>(stats.bytes));
            peak_live.push_back(static_cast<double>(stats.peak_live));
#endif
            c1 = cpu_seconds();
        };

        Outcome first{};
        std::vector<double> times_ms;
        std::vector<double> cpu_ms;
        for (int r = 0; r < warmup + reps; ++r) {
            Outcome outcome = operation(start, stop);
            if (r == 0) {
                first = outcome;
            } else if (outcome.checksum != first.checksum || outcome.items != first.items) {
                std::cerr << "error: repetition " << r << " produced a different result\n";
                return 3;
            }
            if (r >= warmup) {
                times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());
                cpu_ms.push_back((c1 - c0) * 1000.0);
            } else if (!alloc_count.empty()) {
                alloc_count.pop_back();
                alloc_bytes.pop_back();
                peak_live.pop_back();
            }
        }

        std::printf("{\"op\":\"%s\",\"warmup\":%d,\"reps\":%d,\"checksum\":\"%016llx\",\"items\":%llu,",
                    op.c_str(), warmup, reps, static_cast<unsigned long long>(first.checksum),
                    static_cast<unsigned long long>(first.items));
        auto print_array = [](const char* name, const std::vector<double>& values, bool last,
                              const char* format) {
            std::printf("\"%s\":[", name);
            for (std::size_t i = 0; i < values.size(); ++i) {
                if (i) std::printf(",");
                std::printf(format, values[i]);
            }
            std::printf(last ? "]" : "],");
        };
        print_array("times_ms", times_ms, false, "%.6f");
        print_array("cpu_ms", cpu_ms, alloc_count.empty(), "%.6f");
        if (!alloc_count.empty()) {
            print_array("alloc_count", alloc_count, false, "%.0f");
            print_array("alloc_bytes", alloc_bytes, false, "%.0f");
            print_array("peak_live_bytes", peak_live, true, "%.0f");
        }
        std::printf("}\n");
    } catch (const std::exception& e) {
        std::cerr << "error: " << e.what() << '\n';
        return 1;
    }
    return 0;
}
