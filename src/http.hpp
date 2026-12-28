#pragma once
#include <functional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace tachyon {
struct InterruptedTransfer : std::runtime_error {
    using std::runtime_error::runtime_error;
};

// Delivers an ordered byte stream. Packet boundaries are independent of HTTP.
using Receiver = std::function<void(std::string_view)>;
void upload_pack(const std::string& endpoint, const std::string& body, const Receiver& receive);
}
