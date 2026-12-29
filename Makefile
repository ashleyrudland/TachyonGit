FTLC ?= $(if $(wildcard $(TOOLCHAIN)/ftlc),$(TOOLCHAIN)/ftlc,ftlc)
CXX ?= c++
BUILD ?= build
PREFIX ?= /usr/local
STD := -std=c++23
OPT ?= -O3
WARN := -Wall -Wextra -Wpedantic
HOST := $(shell uname -s)-$(shell uname -m)
HTTP := src/http.cpp
TOOLCHAIN ?= $(BUILD)/toolchain
# Opt into the static Linux build with ENGINE=ftlc.
ENGINE ?= $(if $(and $(filter Darwin-arm64,$(HOST)),$(filter ftlc,$(notdir $(firstword $(FTLC))))),ftlc,system)
ifeq ($(ENGINE),ftlc)
IO_CC := $(FTLC) -std=c23
IO_CXX := $(FTLC)
ifeq ($(HOST),Darwin-arm64)
IO_FLAGS := -Isrc/ftlc-macos -include src/ftlc-macos/darwin.h
IO_HEADERS := $(wildcard src/ftlc-macos/*.h src/ftlc-macos/*/*.h)
else ifneq ($(filter Linux-x86_64 Linux-aarch64 Linux-arm64,$(HOST)),)
HTTP := src/ftlc-linux/http.cpp
ZLIB := $(TOOLCHAIN)/zlib-1.4
IO_FLAGS := -I$(ZLIB) -include src/ftlc-linux/linux.hpp
IO_HEADERS := src/ftlc-linux/linux.hpp $(ZLIB)/zlib.h
Z_OBJECTS := $(addprefix $(BUILD)/zlib-,adler32.o crc32.o inffast.o inflate.o inftrees.o zutil.o)
HTTP_TEST_FLAGS := -DTACHYON_HTTP_LOOPBACK
else
$(error ENGINE=ftlc requires Linux arm64/x86-64 or an Apple Silicon Mac)
endif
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
VERIFY := $(BUILD)/$(ENGINE)-sha1.o $(BUILD)/$(ENGINE)-ubc_check.o $(Z_OBJECTS)
HEADERS := $(wildcard src/*.hpp) $(IO_HEADERS) $(BUILD)/.engine $(wildcard $(firstword $(IO_CXX)))
.PHONY: all test test-http install bootstrap FORCE
all: $(BUILD)/tachyon $(BUILD)/tachyon-io $(BUILD)/tgit $(BUILD)/git $(BUILD)/fast/git

bootstrap:
	sh tools/bootstrap-ftlc.sh "$(TOOLCHAIN)"
ifneq ($(ZLIB),)
	sh tools/bootstrap-zlib.sh "$(TOOLCHAIN)"

$(BUILD)/zlib-%.o: $(ZLIB)/%.c $(wildcard $(ZLIB)/*.h) $(BUILD)/.engine | $(BUILD)
	$(IO_CC) $(OPT) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
endif

$(BUILD):
	mkdir -p $@

# Rebuild both programs when the compiler changes in an existing build directory.
$(BUILD)/.engine: FORCE | $(BUILD)
	@printf '%s\n' "$(ENGINE)" "$(FTLC)" "$(IO_CC)" "$(IO_CXX)" | cmp -s - $@ || \
	    printf '%s\n' "$(ENGINE)" "$(FTLC)" "$(IO_CC)" "$(IO_CXX)" > $@

$(BUILD)/$(ENGINE)-%.o: third_party/sha1dc/%.c third_party/sha1dc/sha1.h third_party/sha1dc/ubc_check.h $(BUILD)/.engine | $(BUILD)
	$(IO_CC) $(OPT) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

$(BUILD)/tachyon: src/main.cpp $(BUILD)/.engine $(wildcard $(firstword $(FTLC))) | $(BUILD)
	$(FTLC) $(STD) $(OPT) $< -o $@

$(BUILD)/tachyon-io: $(IO_SOURCES) $(HTTP) $(HEADERS) $(VERIFY) | $(BUILD)
	$(IO_CXX) $(STD) $(OPT) $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) $(IO_SOURCES) $(HTTP) $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/tgit $(BUILD)/git: $(BUILD)/tachyon
	ln -sf tachyon $@

$(BUILD)/fast/git: tools/quick-git | $(BUILD)
	mkdir -p $(BUILD)/fast
	install -m 755 $< $@

$(BUILD)/fixture/tachyon-io: $(IO_SOURCES) tests/local_http.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	mkdir -p $(BUILD)/fixture
	$(IO_CXX) $(STD) -O1 $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(IO_SOURCES) tests/local_http.cpp $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

.PHONY: replay
replay: $(BUILD)/tachyon $(BUILD)/replay/tachyon-io
	cp $(BUILD)/tachyon $(BUILD)/replay/tachyon

$(BUILD)/replay/tachyon-io: $(IO_SOURCES) benchmarks/replay_http.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	mkdir -p $(BUILD)/replay
	$(IO_CXX) $(STD) $(OPT) $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(IO_SOURCES) benchmarks/replay_http.cpp $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/checkout-driver: tests/checkout_driver.cpp src/checkout.cpp src/objects.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	$(IO_CXX) $(STD) -O2 $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(filter %.cpp,$^) $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/graph-driver: tests/graph_driver.cpp src/fast_index.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	$(IO_CXX) $(STD) -O2 $(IO_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(filter %.cpp,$^) $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/http-driver: tests/http_driver.cpp $(HTTP) $(HEADERS) | $(BUILD)
	$(IO_CXX) $(STD) $(OPT) $(IO_FLAGS) $(HTTP_TEST_FLAGS) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(filter %.cpp,$^) $(LDFLAGS) $(LDLIBS) -o $@

# Separate so that the offline suite still works in sandboxes that forbid bind().
test-http: $(BUILD)/http-driver
	python3 -B tests/http_loopback.py $(BUILD)/http-driver

test: all $(BUILD)/fixture/tachyon-io $(BUILD)/checkout-driver $(BUILD)/graph-driver
	cp $(BUILD)/tachyon $(BUILD)/fixture/tachyon
	python3 tests/integration.py $(BUILD)/fixture/tachyon
	python3 -B tests/fused.py $(BUILD)/fixture/tachyon
	python3 tests/history.py $(BUILD)/fixture/tachyon
	python3 tests/cli.py $(BUILD)/git
	python3 tests/pack.py $(BUILD)/tachyon-io
	python3 tests/graph.py $(BUILD)
	python3 tests/checkout.py $(BUILD)
	python3 tests/installer.py $(BUILD)
	python3 -B tests/action.py
	python3 -B tests/actions_trial.py
	python3 -B tests/actions_report.py
	python3 -B tests/ftlc_stream.py $(BUILD)/tachyon-io

install: all
	install -d "$(DESTDIR)$(PREFIX)/bin"
	@test ! -e "$(DESTDIR)$(PREFIX)/bin/tgit" && test ! -L "$(DESTDIR)$(PREFIX)/bin/tgit" || \
		test "$$(readlink "$(DESTDIR)$(PREFIX)/bin/tgit")" = tachyon || \
		{ echo "Refusing to replace existing tgit" >&2; exit 1; }
	install -m 755 $(BUILD)/tachyon $(BUILD)/tachyon-io "$(DESTDIR)$(PREFIX)/bin/"
	ln -sf tachyon "$(DESTDIR)$(PREFIX)/bin/tgit"
