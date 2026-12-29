#pragma once
using CC_LONG = unsigned int;
extern "C" unsigned char* CC_SHA1(const void*, CC_LONG, unsigned char*)
    __attribute__((import_name("CC_SHA1")));
