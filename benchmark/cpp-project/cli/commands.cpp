#include "commands.hpp"

#include <fstream>
#include <sstream>
#include <stdexcept>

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

namespace streambench::cli {

namespace {

bool is_snapshot_path(const std::string& path) {
    return path.size() >= 7 && path.compare(path.size() - 7, 7, ".sbsnap") == 0;
}

std::vector<Event> load_events(const std::string& path) {
    if (is_snapshot_path(path)) {
        return read_snapshot(path);
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw std::runtime_error("cannot open " + path);
    }
    std::ostringstream buffer;
    buffer << in.rdbuf();
    return parse_events(buffer.str());
}

std::vector<std::string> split_list(const std::string& text) {
    std::vector<std::string> items;
    std::string item;
    std::istringstream in(text);
    while (std::getline(in, item, ',')) {
        if (!item.empty()) {
            items.push_back(item);
        }
    }
    return items;
}

std::string option(const Invocation& inv, const std::string& name, const std::string& fallback) {
    auto it = inv.options.find(name);
    return it == inv.options.end() ? fallback : it->second;
}

const std::string& single_input(const Invocation& inv) {
    if (inv.inputs.size() != 1) {
        throw std::invalid_argument(inv.command + " expects exactly one input file");
    }
    return inv.inputs.front();
}

int cmd_summarize(const Invocation& inv, std::ostream& out) {
    out << format_summary_table(summarize_by_key(load_events(single_input(inv))));
    return 0;
}

int cmd_filter(const Invocation& inv, std::ostream& out) {
    FilterSpec spec;
    spec.keys = split_list(option(inv, "keys", ""));
    spec.categories = split_list(option(inv, "categories", ""));
    if (inv.options.count("min")) spec.min_value = std::stod(inv.options.at("min"));
    if (inv.options.count("max")) spec.max_value = std::stod(inv.options.at("max"));
    if (inv.options.count("from")) spec.from = std::stoll(inv.options.at("from"));
    if (inv.options.count("to")) spec.to = std::stoll(inv.options.at("to"));
    spec.required_flags = static_cast<std::uint32_t>(std::stoul(option(inv, "flags", "0")));
    out << format_events_csv(filter_events(load_events(single_input(inv)), spec));
    return 0;
}

int cmd_rolling(const Invocation& inv, std::ostream& out) {
    std::vector<Event> events = load_events(single_input(inv));
    auto points = rolling_stats(events, std::stoll(option(inv, "window", "60000000")));
    out << "timestamp,key,count,min,max\n";
    for (std::size_t i = 0; i < events.size(); ++i) {
        out << events[i].timestamp << ',' << events[i].key << ',' << points[i].count << ','
            << points[i].min << ',' << points[i].max << '\n';
    }
    return 0;
}

int cmd_anomalies(const Invocation& inv, std::ostream& out) {
    AnomalyConfig config;
    config.window = std::stoul(option(inv, "window", "64"));
    config.tolerance = std::stod(option(inv, "tolerance", "10"));
    std::vector<Event> events = load_events(single_input(inv));
    out << "index,timestamp,key,value,median\n";
    for (const Anomaly& a : detect_anomalies(events, config)) {
        out << a.index << ',' << events[a.index].timestamp << ',' << events[a.index].key << ','
            << a.value << ',' << a.median << '\n';
    }
    return 0;
}

int cmd_sort(const Invocation& inv, std::ostream& out) {
    std::vector<Event> events = load_events(single_input(inv));
    sort_events(events);
    out << format_events_csv(events);
    return 0;
}

int cmd_dedup(const Invocation& inv, std::ostream& out) {
    out << format_events_csv(dedup_events(load_events(single_input(inv))));
    return 0;
}

int cmd_sessions(const Invocation& inv, std::ostream& out) {
    auto sessions = sessionize(load_events(single_input(inv)), std::stoll(option(inv, "gap", "300000000")));
    out << "key,start,end,count,total\n";
    for (const Session& s : sessions) {
        out << s.key << ',' << s.start << ',' << s.end << ',' << s.count << ',' << s.total << '\n';
    }
    return 0;
}

int cmd_merge(const Invocation& inv, std::ostream& out) {
    std::vector<std::vector<Event>> shards;
    for (const std::string& path : inv.inputs) {
        shards.push_back(load_events(path));
    }
    out << format_events_csv(merge_shards(shards));
    return 0;
}

int cmd_validate(const Invocation& inv, std::ostream& out) {
    ValidationRules rules;
    rules.key_pattern = option(inv, "key-pattern", rules.key_pattern);
    rules.categories = split_list(option(inv, "categories", ""));
    if (inv.options.count("min")) rules.min_value = std::stod(inv.options.at("min"));
    if (inv.options.count("max")) rules.max_value = std::stod(inv.options.at("max"));
    auto issues = validate_events(load_events(single_input(inv)), rules);
    out << "index,issue\n";
    for (const ValidationIssue& issue : issues) {
        out << issue.index << ',' << to_string(issue.kind) << '\n';
    }
    return issues.empty() ? 0 : 1;
}

int cmd_convert(const Invocation& inv, std::ostream& out) {
    std::string target = option(inv, "output", "");
    if (target.empty()) {
        throw std::invalid_argument("convert requires --output");
    }
    std::vector<Event> events = load_events(single_input(inv));
    if (is_snapshot_path(target)) {
        write_snapshot(target, events);
    } else {
        std::ofstream file(target, std::ios::binary | std::ios::trunc);
        file << format_events_csv(events);
    }
    out << "wrote " << events.size() << " events to " << target << '\n';
    return 0;
}

}  // namespace

void print_usage(std::ostream& out) {
    out << "usage: streambench <command> [--option value ...] <input> [<input> ...]\n"
           "inputs are event CSV files, or snapshots when the name ends in .sbsnap\n"
           "commands:\n"
           "  summarize                     per-key count/sum/min/max/mean table\n"
           "  filter    [--keys a,b] [--categories c,d] [--min x] [--max y]\n"
           "            [--from t] [--to t] [--flags mask]\n"
           "  rolling   [--window us]       per-event rolling count/min/max per key\n"
           "  anomalies [--window n] [--tolerance x]\n"
           "  sort                          order by timestamp, then key\n"
           "  dedup                         drop exact duplicate events\n"
           "  sessions  [--gap us]          per-key activity sessions\n"
           "  merge     <shard> <shard> ... merge timestamp-sorted shards\n"
           "  validate  [--key-pattern re] [--categories c,d] [--min x] [--max y]\n"
           "  convert   --output <file>     rewrite as CSV or .sbsnap\n";
}

int run(const Invocation& inv, std::ostream& out, std::ostream& err) {
    try {
        if (inv.command == "summarize") return cmd_summarize(inv, out);
        if (inv.command == "filter") return cmd_filter(inv, out);
        if (inv.command == "rolling") return cmd_rolling(inv, out);
        if (inv.command == "anomalies") return cmd_anomalies(inv, out);
        if (inv.command == "sort") return cmd_sort(inv, out);
        if (inv.command == "dedup") return cmd_dedup(inv, out);
        if (inv.command == "sessions") return cmd_sessions(inv, out);
        if (inv.command == "merge") return cmd_merge(inv, out);
        if (inv.command == "validate") return cmd_validate(inv, out);
        if (inv.command == "convert") return cmd_convert(inv, out);
        if (inv.command == "help" || inv.command == "--help") {
            print_usage(out);
            return 0;
        }
        err << "unknown command '" << inv.command << "'\n";
        print_usage(err);
        return 2;
    } catch (const std::exception& e) {
        err << "error: " << e.what() << '\n';
        return 1;
    }
}

}  // namespace streambench::cli
