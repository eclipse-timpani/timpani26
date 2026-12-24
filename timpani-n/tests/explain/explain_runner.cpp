// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// explain_runner: reads one scenario file (.scn) and prints, as JSON Lines on
// stdout, the steps of the CBS budget rules of src/bpf/job_fsm.h, of the TT
// layer (a TT task on the same CPU, restated from timpani.bpf.c and
// timpani-n user space) and of the Event/Job layer (posts, Jobs, generated
// deadline steps; restated from libtimpani_evt and TIMPANI-N).
// MODEL, NOT A MEASUREMENT. Format and limits: README.md next to this file.
//
// Exit status: 0 success, 1 scenario error (nothing on stdout, one line on
// stderr with the line number), 2 wrong command line or unreadable file,
// 3 internal error (the header returned a combination the model excludes).

#include <fstream>
#include <iostream>
#include <optional>
#include <string>
#include <vector>

#include "explain_scenario.h"

namespace
{

constexpr const char* PROGRAM = "explain_runner";
constexpr int EXPECTED_ARGC = 2;

void print_usage()
{
    std::cerr << "usage: " << PROGRAM << " <scenario.scn>\n";
}

std::optional<std::vector<std::string>> read_lines(const std::string& path)
{
    std::ifstream file(path);
    if (!file.is_open())
        return std::nullopt;

    std::vector<std::string> lines;
    std::string line;
    while (std::getline(file, line))
        lines.push_back(line);
    if (file.bad())
        return std::nullopt;
    return lines;
}

void print_error(const std::string& path,
                 const explain::ScenarioResult& result)
{
    const char* kind =
        result.exit_code == explain::EXIT_INTERNAL ? "internal error: " : "";
    std::cerr << PROGRAM << ": " << path << ":" << result.error_line << ": "
              << kind << result.error << "\n";
}

}  // namespace

int main(int argc, char** argv)
{
    if (argc != EXPECTED_ARGC) {
        print_usage();
        return explain::EXIT_USAGE;
    }

    const std::string path = argv[1];
    const std::optional<std::vector<std::string>> lines = read_lines(path);
    if (!lines) {
        std::cerr << PROGRAM << ": cannot read " << path << "\n";
        print_usage();
        return explain::EXIT_USAGE;
    }

    const explain::ScenarioResult result = explain::run_scenario(*lines);
    if (result.exit_code != explain::EXIT_OK) {
        print_error(path, result);
        return result.exit_code;
    }

    for (const std::string& line : result.lines)
        std::cout << line << "\n";
    std::cout.flush();
    return std::cout.good() ? explain::EXIT_OK : explain::EXIT_INTERNAL;
}
