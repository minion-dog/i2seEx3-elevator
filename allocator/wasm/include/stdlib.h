/* stdlib.h for the WebAssembly build: strtod is answered by the page (allocator/wasm/libc_shim.c). */
#ifndef WASM_STDLIB_H
#define WASM_STDLIB_H
#include <stddef.h>
double strtod(const char *text, char **end);
#endif
