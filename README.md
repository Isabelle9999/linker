# linker

> Reusable Rocq proofs across programs, for C library code compiled to RISC-V.

**Status:** design stage. This page describes the finished tool. The
[contents table](#what-is-included) shows what is built so far.

## Why

Most programs contain the same library code: `memcpy`, `malloc`, zlib. A proof
about that compiled code is usually tied to one program, because it names the
exact address where the code sits. When another program contains the same code at
a different address, the proof has to be copied, changed and checked again.

linker proves the function once, for any address. Every program that contains
the same code can then reuse that proof.

## How it works

An ordinary linker joins compiled pieces into one program. This one joins the
proofs of those pieces into one proof about the program.

```
                          +--> program A, memcpy at 0xb4adc
memcpy: code + one proof -+--> program B, memcpy at 0xb4d24
                          +--> program C, memcpy at 0xb43f8
```

1. **Package.** A package holds one function: its machine code, what the caller
   must do, what the function guarantees, and a proof that holds at any address.
2. **Link.** linker finds the same code in a program and checks that it is
   there. The function is not proved again.
3. **Compose.** When a function calls another, its proof relies on what the
   other one guarantees. Linking supplies that function's package.

In Rocq, the theorem in a package has this shape:

```coq
Theorem memcpy_any : forall program base,
  code_at program base memcpy_code ->
  memcpy_spec program base.
```

linker starts from the published proofs in `oss-verify-proofs` and uses the same
machine model.

## Usage

```bash
python -m linker census memcpy                 # which programs contain this code?
python -m linker lift memcpy                   # turn an existing proof into a package
python -m linker link memcpy --into PROGRAM    # reuse the package in a program
python check.py                                # check everything, proofs included
```

## What is included

| Part | What it gives you | State |
|---|---|---|
| C runtime | packages for `memcpy`, `memset`, `strlen`, `memchr`, `malloc` and `free` | planned |
| zlib | packages for the zlib functions a real program uses | planned |
| zpipe | a complete program proved by reusing the zlib packages | planned |
| Caller rules | what a program must do when it calls zlib, each with a small program showing what breaks without it | planned |
| Checker | a build of zlib that reports the rule a program broke, and where | planned |
| Coverage | which real programs follow the rules | planned |
| json-c, OpenSSL | the same method on two more libraries | planned |

## What a proof here does not cover

- **Different compiled code.** A package applies only where the machine code is
  the same. Another compiler, compiler setting or processor needs its own proof.
- **The program's own code.** Linking covers the library functions. The rest of
  the program still needs a proof.
- **Callers that break the rules.** A guarantee holds only when the caller does
  its part.
- **Anything outside the model.** The proofs are about 64-bit RISC-V Linux
  programs with one thread, and they trust the machine model and Rocq.

## License

MIT. Adapted proofs keep their own notices.
