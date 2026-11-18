#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <sstream>

#include "check.hpp"
#include "commands.hpp"

using streambench::cli::Invocation;

namespace {

std::filesystem::path temp_path(const std::string& name) {
    const char* dir = std::getenv("STREAMBENCH_TEST_TMP");
    return std::filesystem::path(dir ? dir : ".") / name;
}

int run(Invocation inv, std::string& out, std::string& err) {
    std::ostringstream o, e;
    int code = streambench::cli::run(inv, o, e);
    out = o.str();
    err = e.str();
    return code;
}

}  // namespace

TEST(summarize_and_convert) {
    auto csv = temp_path("cli.csv");
    std::ofstream(csv) << "timestamp,key,category,value,flags\n2,b,cpu,4,0\n1,a,cpu,1,0\n3,b,cpu,2,0\n";
    std::string out, err;
    CHECK(run({"summarize", {}, {csv.string()}}, out, err) == 0);
    CHECK(out == "key  count    sum    min    max   mean\n"
                 "a        1  1.000  1.000  1.000  1.000\n"
                 "b        2  6.000  2.000  4.000  3.000\n");
    auto snap = temp_path("cli.sbsnap");
    CHECK(run({"convert", {{"output", snap.string()}}, {csv.string()}}, out, err) == 0);
    CHECK(run({"sort", {}, {snap.string()}}, out, err) == 0);
    CHECK(out == "timestamp,key,category,value,flags\n1,a,cpu,1.000000,0\n2,b,cpu,4.000000,0\n3,b,cpu,2.000000,0\n");
}

TEST(errors_are_reported) {
    auto bad = temp_path("cli-bad.csv");
    std::ofstream(bad) << "1,a,cpu,1,0\n2,a,cpu\n";
    std::string out, err;
    CHECK(run({"dedup", {}, {bad.string()}}, out, err) == 1);
    CHECK(err.find("line 2") != std::string::npos);
    CHECK(run({"nonsense", {}, {}}, out, err) == 2);
}

TEST_MAIN()
