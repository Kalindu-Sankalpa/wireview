PYTHON ?= /usr/bin/python3
CLANG ?= clang
ARCH_INCLUDE ?= /usr/include/$(shell gcc -dumpmachine)

.PHONY: all test clean
all: build/traffic.bpf.o

build/traffic.bpf.o: wireview/traffic.bpf.c
	mkdir -p build
	$(CLANG) -O2 -g -Wall -Werror -target bpf -I$(ARCH_INCLUDE) -c $< -o $@

test: all
	$(PYTHON) -m unittest discover -s tests -v

clean:
	rm -f build/traffic.bpf.o

.PHONY: package
package: all
	./packaging/make-deb
