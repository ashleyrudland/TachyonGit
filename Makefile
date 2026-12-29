FTLC ?= $(if $(wildcard $(BUILD)/toolchain/ftlc),$(BUILD)/toolchain/ftlc,ftlc)
CXX ?= c++
BUILD ?= build
PREFIX ?= /usr/local
STD := -std=c++23
OPT ?= -O3
WARN := -Wall -Wextra -Wpedantic
HOST := $(shell uname -s)-$(shell uname -m)
# Only FTLC's Darwin arm64 backend supports these native library imports.
ENGINE ?= $(if $(and $(filter Darwin-arm64,$(HOST)),$(filter ftlc,$(notdir $(firstword $(FTLC))))),ftlc,system)
ifeq ($(ENGINE),ftlc)
ifneq ($(HOST),Darwin-arm64)
$(error ENGINE=ftlc requires an Apple Silicon Mac)
endif
IO_CC := $(FTLC) -std=c23
IO_CXX := $(FTLC)
IO_FLAGS := -Isrc/ftlc-macos -include src/ftlc-macos/darwin.h
IO_HEADERS := $(wildcard src/ftlc-macos/*.h src/ftlc-macos/*/*.h)
else ifeq ($(ENGINE),system)
IO_CC := $(CC)
IO_CXX := $(CXX)
IO_FLAGS := $(WARN)
LDLIBS := -lcurl -lz -pthread
ifeq ($(shell uname -s),Linux)
LDLIBS += -lcrypto
endif
else
$(error ENGINE must be ftlc or system)
endif

IO_SOURCES := src/io.cpp src/history.cpp src/hydrate.cpp src/objects.cpp src/transport.cpp src/fast_index.cpp src/checkout.cpp
VERIFY := $(BUILD)/$(ENGINE)-sha1.o $(BUILD)/$(ENGINE)-ubc_check.o
HEADERS := $(wildcard src/*.hpp) $(IO_HEADERS) $(BUILD)/.engine
.PHONY: all test test-http install bootstrap FORCE
all: $(BUILD)/tachyon $(BUILD)/tachyon-io $(BUILD)/tgit $(BUILD)/git $(BUILD)/fast/git

bootstrap:
	sh tools/bootstrap-ftlc.sh "$(BUILD)/toolchain"

$(BUILD):
	mkdir -p $@

# A compiler switch must relink the helper even when both sets of objects exist.
$(BUILD)/.engine: FORCE | $(BUILD)
	@echo "$(ENGINE)" | cmp -s - $@ || echo "$(ENGINE)" > $@

$(BUILD)/$(ENGINE)-%.o: third_party/sha1dc/%.c third_party/sha1dc/sha1.h third_party/sha1dc/ubc_check.h | $(BUILD)
	$(IO_CC) $(OPT) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

$(BUILD)/tachyon: src/main.cpp | $(BUILD)
	$(FTLC) $(STD) $(OPT) $< -o $@

$(BUILD)/tachyon-io: $(IO_SOURCES) src/http.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	$(IO_CXX) $(STD) $(OPT) $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) $(IO_SOURCES) src/http.cpp $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/tgit $(BUILD)/git: $(BUILD)/tachyon
	ln -sf tachyon $@

$(BUILD)/fast/git: tools/quick-git | $(BUILD)
	mkdir -p $(BUILD)/fast
	install -m 755 $< $@

$(BUILD)/fixture/tachyon-io: $(IO_SOURCES) tests/local_http.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	mkdir -p $(BUILD)/fixture
	$(IO_CXX) $(STD) -O1 $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(IO_SOURCES) tests/local_http.cpp $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/checkout-driver: tests/checkout_driver.cpp src/checkout.cpp src/objects.cpp $(HEADERS) | $(BUILD)
	$(IO_CXX) $(STD) -O2 $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(filter %.cpp,$^) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/graph-driver: tests/graph_driver.cpp src/fast_index.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	$(IO_CXX) $(STD) -O2 $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(filter %.cpp,$^) $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/http-driver: tests/http_driver.cpp src/http.cpp $(HEADERS) | $(BUILD)
	$(IO_CXX) $(STD) $(OPT) $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(filter %.cpp,$^) $(LDFLAGS) $(LDLIBS) -o $@

# Separate so that the offline suite still works in sandboxes that forbid bind().
test-http: $(BUILD)/http-driver
	python3 -B tests/http_loopback.py $(BUILD)/http-driver

test: all $(BUILD)/fixture/tachyon-io $(BUILD)/checkout-driver $(BUILD)/graph-driver
	cp $(BUILD)/tachyon $(BUILD)/fixture/tachyon
	python3 tests/integration.py $(BUILD)/fixture/tachyon
	python3 tests/history.py $(BUILD)/fixture/tachyon
	python3 tests/cli.py $(BUILD)/git
	python3 tests/pack.py $(BUILD)/tachyon-io
	python3 tests/graph.py $(BUILD)
	python3 tests/checkout.py $(BUILD)
	python3 tests/installer.py $(BUILD)
	python3 -B tests/action.py
	python3 -B tests/actions_trial.py
	python3 -B tests/actions_report.py

install: all
	install -d "$(DESTDIR)$(PREFIX)/bin"
	@test ! -e "$(DESTDIR)$(PREFIX)/bin/tgit" && test ! -L "$(DESTDIR)$(PREFIX)/bin/tgit" || \
		test "$$(readlink "$(DESTDIR)$(PREFIX)/bin/tgit")" = tachyon || \
		{ echo "Refusing to replace existing tgit" >&2; exit 1; }
	install -m 755 $(BUILD)/tachyon $(BUILD)/tachyon-io "$(DESTDIR)$(PREFIX)/bin/"
	ln -sf tachyon "$(DESTDIR)$(PREFIX)/bin/tgit"
