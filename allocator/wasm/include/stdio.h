/* stdio.h for the WebAssembly build: snprintf with only "%ld" and "%.17g" (allocator/wasm/libc_shim.c). */
#ifndef WASM_STDIO_H
#define WASM_STDIO_H
#include <stddef.h>
int snprintf(char *out, size_t cap, const char *format, ...);
#endif
