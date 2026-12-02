/* string.h for the WebAssembly build: only what allocator/core uses (allocator/wasm/libc_shim.c). */
#ifndef WASM_STRING_H
#define WASM_STRING_H
#include <stddef.h>
void *memset(void *dst, int value, size_t count);
void *memcpy(void *dst, const void *src, size_t count);
size_t strlen(const char *text);
int strcmp(const char *a, const char *b);
int strncmp(const char *a, const char *b, size_t count);
char *strpbrk(const char *text, const char *accept);
void *memmove(void *dst, const void *src, size_t count);
char *strchr(const char *text, int value);
int memcmp(const void *a, const void *b, size_t count);
#endif
