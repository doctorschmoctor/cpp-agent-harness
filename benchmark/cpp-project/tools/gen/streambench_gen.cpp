// Deterministic synthetic workload generator for streambench.
//
// Output depends only on the options (including --seed). The generator uses
// its own PRNG instead of <random> distributions, whose output varies between
// standard libraries. It does not link the streambench library.

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
#include <string>
#include <vector>

namespace {

constexpr const char* kVersion = "streambench_gen 1.0";

struct SplitMix64 {
    std::uint64_t state;
    std::uint64_t next() {
        std::uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        return z ^ (z >> 31);
    }
    double uniform() { return static_cast<double>(next() >> 11) * 0x1.0p-53; }
    std::uint64_t below(std::uint64_t n) { return n == 0 ? 0 : next() % n; }
};

struct Options {
    std::uint64_t events = 100000;
    std::uint64_t keys = 1000;
    std::uint64_t categories = 8;
    std::uint64_t seed = 1;
    std::int64_t start = 1700000000000000LL;
    std::int64_t step = 1000;      // mean microseconds between events
    double skew = 1.0;             // key popularity: 1 uniform, larger = more skewed
    double disorder = 0.0;         // probability an event swaps with its predecessor
    double duplicates = 0.0;       // probability an event repeats an earlier one
    double spikes = 0.001;         // probability of an outlier value
    std::string key_style = "short";
    int decimals = 3;              // -1 mixes 0..6 decimals
    bool header = true;
    std::string format = "csv";
    std::string output = "-";
};

const char* kCategories[] = {"cpu", "mem", "disk", "net", "temp", "load", "io", "gpu",
                             "fan", "power", "latency", "errors", "queue", "cache", "swap", "irq"};

std::string make_key(const Options& opt, std::uint64_t index) {
    char buffer[96];
    if (opt.key_style == "long") {
        static const char* regions[] = {"us-east", "us-west", "eu-central", "ap-south"};
        std::snprintf(buffer, sizeof buffer, "%s.rack-%03llu.host-%05llu.agent", regions[index % 4],
                      static_cast<unsigned long long>(index / 40),
                      static_cast<unsigned long long>(index));
    } else if (opt.key_style == "mixed") {
        if (index % 3 == 0) {
            std::snprintf(buffer, sizeof buffer, "h%llu", static_cast<unsigned long long>(index));
        } else {
            std::snprintf(buffer, sizeof buffer, "cluster-%02llu/node-%05llu/sensor",
                          static_cast<unsigned long long>(index % 17),
                          static_cast<unsigned long long>(index));
        }
    } else {
        std::snprintf(buffer, sizeof buffer, "host-%05llu", static_cast<unsigned long long>(index));
    }
    return buffer;
}

struct Record {
    std::int64_t timestamp;
    std::uint64_t key;
    std::uint64_t category;
    std::string value_text;
    double value;
    std::uint32_t flags;
};

std::vector<Record> generate(const Options& opt) {
    SplitMix64 rng{opt.seed};
    std::vector<double> level(opt.keys);
    for (double& l : level) {
        l = 10.0 + rng.uniform() * 90.0;
    }
    std::vector<Record> records;
    records.reserve(opt.events);
    std::int64_t now = opt.start;
    for (std::uint64_t i = 0; i < opt.events; ++i) {
        if (!records.empty() && rng.uniform() < opt.duplicates) {
            records.push_back(records[rng.below(records.size())]);
            continue;
        }
        now += static_cast<std::int64_t>(rng.below(static_cast<std::uint64_t>(2 * opt.step) + 1));
        Record r;
        r.timestamp = now;
        r.key = static_cast<std::uint64_t>(std::pow(rng.uniform(), opt.skew) * static_cast<double>(opt.keys));
        if (r.key >= opt.keys) r.key = opt.keys - 1;
        r.category = (r.key * 7 + rng.below(3)) % opt.categories;
        double v = level[r.key] + (rng.uniform() - 0.5) * 10.0;
        if (rng.uniform() < opt.spikes) {
            v += (rng.uniform() < 0.5 ? -1.0 : 1.0) * (50.0 + rng.uniform() * 500.0);
        }
        int decimals = opt.decimals >= 0 ? opt.decimals : static_cast<int>(rng.below(7));
        char buffer[64];
        std::snprintf(buffer, sizeof buffer, "%.*f", decimals, v);
        r.value_text = buffer;
        r.value = std::strtod(buffer, nullptr);
        r.flags = static_cast<std::uint32_t>(rng.below(16));
        records.push_back(std::move(r));
        if (records.size() >= 2 && rng.uniform() < opt.disorder) {
            std::swap(records[records.size() - 1], records[records.size() - 2]);
        }
    }
    return records;
}

void put_le(std::string& out, std::uint64_t value, int bytes) {
    for (int i = 0; i < bytes; ++i) {
        out.push_back(static_cast<char>((value >> (8 * i)) & 0xff));
    }
}

std::string render_snapshot(const Options& opt, const std::vector<Record>& records) {
    std::string out = "SBSNAP01";
    put_le(out, 1, 4);
    put_le(out, records.size(), 8);
    for (const Record& r : records) {
        std::string key = make_key(opt, r.key);
        std::string category = kCategories[r.category];
        put_le(out, static_cast<std::uint64_t>(r.timestamp), 8);
        put_le(out, key.size(), 2);
        out += key;
        put_le(out, category.size(), 2);
        out += category;
        std::uint64_t bits;
        std::memcpy(&bits, &r.value, sizeof bits);
        put_le(out, bits, 8);
        put_le(out, r.flags, 4);
    }
    return out;
}

std::string render_csv(const Options& opt, const std::vector<Record>& records) {
    std::string out;
    if (opt.header) {
        out += "timestamp,key,category,value,flags\n";
    }
    for (const Record& r : records) {
        out += std::to_string(r.timestamp);
        out += ',';
        out += make_key(opt, r.key);
        out += ',';
        out += kCategories[r.category];
        out += ',';
        out += r.value_text;
        out += ',';
        out += std::to_string(r.flags);
        out += '\n';
    }
    return out;
}

void usage() {
    std::cerr << "usage: streambench_gen [--events N] [--keys N] [--categories N<=16] [--seed N]\n"
                 "  [--start us] [--step us] [--skew x] [--disorder p] [--duplicates p] [--spikes p]\n"
                 "  [--key-style short|long|mixed] [--decimals d|-1] [--header 0|1]\n"
                 "  [--format csv|sbsnap] [--output path|-] [--version]\n";
}

}  // namespace

int main(int argc, char** argv) {
    Options opt;
    for (int i = 1; i < argc; ++i) {
        std::string name = argv[i];
        if (name == "--version") {
            std::cout << kVersion << '\n';
            return 0;
        }
        if (i + 1 >= argc || name.rfind("--", 0) != 0) {
            usage();
            return 2;
        }
        std::string value = argv[++i];
        try {
            if (name == "--events") opt.events = std::stoull(value);
            else if (name == "--keys") opt.keys = std::stoull(value);
            else if (name == "--categories") opt.categories = std::stoull(value);
            else if (name == "--seed") opt.seed = std::stoull(value);
            else if (name == "--start") opt.start = std::stoll(value);
            else if (name == "--step") opt.step = std::stoll(value);
            else if (name == "--skew") opt.skew = std::stod(value);
            else if (name == "--disorder") opt.disorder = std::stod(value);
            else if (name == "--duplicates") opt.duplicates = std::stod(value);
            else if (name == "--spikes") opt.spikes = std::stod(value);
            else if (name == "--key-style") opt.key_style = value;
            else if (name == "--decimals") opt.decimals = std::stoi(value);
            else if (name == "--header") opt.header = value != "0";
            else if (name == "--format") opt.format = value;
            else if (name == "--output") opt.output = value;
            else {
                usage();
                return 2;
            }
        } catch (const std::exception&) {
            std::cerr << "invalid value for " << name << '\n';
            return 2;
        }
    }
    if (opt.keys == 0 || opt.categories == 0 || opt.categories > 16 || opt.step < 0 ||
        opt.decimals > 9) {
        usage();
        return 2;
    }
    std::vector<Record> records = generate(opt);
    std::string data = opt.format == "sbsnap" ? render_snapshot(opt, records) : render_csv(opt, records);
    if (opt.output == "-") {
        std::cout.write(data.data(), static_cast<std::streamsize>(data.size()));
    } else {
        std::ofstream out(opt.output, std::ios::binary | std::ios::trunc);
        out.write(data.data(), static_cast<std::streamsize>(data.size()));
        if (!out) {
            std::cerr << "failed writing " << opt.output << '\n';
            return 1;
        }
    }
    return 0;
}
