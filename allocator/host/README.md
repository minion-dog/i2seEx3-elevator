# allocator/host/: the programs that run the allocator core on a PC

- `standin.c`: the PC stand-in. `standin --port N` answers over TCP on 127.0.0.1 (port 0 picks a free one and prints it); `standin --stdio` answers on its standard input and output. Built by `tools/c_build.py`.
- `echo_server.c`: the tiny echo server of milestone M0. `tools/tool_check.py` uses it to prove that this PC can build and run a C program with sockets.
