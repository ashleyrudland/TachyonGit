// Exercise the native implementations directly so Git fallback cannot mask a regression.
#include "checkout.hpp"
#include "objects.hpp"

#include <iostream>
#include <string_view>

int main(int argc, char** argv) {
    if (argc < 3) return 2;
    constexpr int fallback = 42;
    std::string_view command(argv[1]);
    if (command == "checkout" && argc == 4)
        return tachyon::checkout(argv[2], argv[3]) ? 0 : fallback;
    if (command == "read")
        return tachyon::try_read_command({argv + 2, argv + argc}).value_or(fallback);
    if (command != "batch" || argc != 3) return 2;

    std::vector<std::string> ids;
    for (std::string id; std::getline(std::cin, id);) ids.push_back(id);
    try {
        auto objects = tachyon::read_objects(argv[2], ids);
        for (size_t i = 0; i < ids.size(); ++i) {
            const auto& obj = objects.at(i);
            std::cout << ids[i] << ' ' << obj.type << ' ' << obj.data.size() << '\n'
                      << obj.data << '\n';
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return fallback;
    }
}
