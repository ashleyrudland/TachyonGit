# FTLC provides its own runtime and cannot link the platform's curl, zlib or
# crypto libraries. Keep OS integration in a separate C++23 executable.
FTLC ?= $(if $(wildcard $(BUILD)/toolchain/ftlc),$(BUILD)/toolchain/ftlc,ftlc)
CXX ?= c++
BUILD ?= build
PREFIX ?= /usr/local
STD := -std=c++23
OPT ?= -O3
WARN := -Wall -Wextra -Wpedantic
LDLIBS := -lcurl -lz -pthread
ifeq ($(shell uname -s),Linux)
LDLIBS += -lcrypto
endif

IO_SOURCES := src/io.cpp src/history.cpp src/hydrate.cpp src/objects.cpp src/transport.cpp src/fast_index.cpp src/checkout.cpp
VERIFY := $(BUILD)/sha1.o $(BUILD)/ubc_check.o
HEADERS := $(wildcard src/*.hpp)
.PHONY: all test install bootstrap
all: $(BUILD)/tachyon $(BUILD)/tachyon-io $(BUILD)/tgit $(BUILD)/git $(BUILD)/fast/git

bootstrap:
	sh tools/bootstrap-ftlc.sh "$(BUILD)/toolchain"

$(BUILD):
	mkdir -p $@

$(BUILD)/%.o: third_party/sha1dc/%.c third_party/sha1dc/sha1.h third_party/sha1dc/ubc_check.h | $(BUILD)
	$(CC) $(OPT) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

$(BUILD)/tachyon: src/main.cpp | $(BUILD)
	$(FTLC) $(STD) $(OPT) $< -o $@

$(BUILD)/tachyon-io: $(IO_SOURCES) src/http.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	$(CXX) $(STD) $(OPT) $(WARN) $(CPPFLAGS) $(CXXFLAGS) $(IO_SOURCES) src/http.cpp $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

$(BUILD)/tgit $(BUILD)/git: $(BUILD)/tachyon
	ln -sf tachyon $@

$(BUILD)/fast/git: tools/quick-git | $(BUILD)
	mkdir -p $(BUILD)/fast
	install -m 755 $< $@

$(BUILD)/fixture/tachyon-io: $(IO_SOURCES) tests/local_http.cpp $(HEADERS) $(VERIFY) | $(BUILD)
	mkdir -p $(BUILD)/fixture
	$(CXX) $(STD) -O1 $(WARN) $(CPPFLAGS) $(CXXFLAGS) -Isrc $(IO_SOURCES) tests/local_http.cpp $(VERIFY) $(LDFLAGS) $(LDLIBS) -o $@

test: all $(BUILD)/fixture/tachyon-io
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
