from random import Random

# data, exit, output
inputs = {
    "empty": (bytes(6), 0, ""),
    "text": (bytes(6) + b"hello hello hello", 0, ""),
    "random": (bytes(6) + Random(0).randbytes(4000), 0, ""),
    "short": (bytes(3), 2, "input shorter than header"),
}
