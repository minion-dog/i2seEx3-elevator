/* math.h for the WebAssembly build: sqrt, floor and ceil are single WebAssembly instructions. */
#ifndef WASM_MATH_H
#define WASM_MATH_H
#define HUGE_VAL (__builtin_huge_val())
#define sqrt(x) __builtin_sqrt(x)
#define floor(x) __builtin_floor(x)
#define ceil(x) __builtin_ceil(x)
#define fabs(x) __builtin_fabs(x)
#endif
