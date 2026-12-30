FROM python:3.11-slim-trixie@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d AS python

FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
ARG snapshot=20261218T000000Z
RUN printf '%s\n' \
      'Types: deb' \
      "URIs: http://snapshot.debian.org/archive/debian/${snapshot}" \
      'Suites: trixie trixie-updates' \
      'Components: main' \
      'Check-Valid-Until: no' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' \
      '' \
      'Types: deb' \
      "URIs: http://snapshot.debian.org/archive/debian-security/${snapshot}" \
      'Suites: trixie-security' \
      'Components: main' \
      'Check-Valid-Until: no' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' \
      > /etc/apt/sources.list.d/debian.sources && \
    apt-get update --error-on=any && \
    apt-get install -y --no-install-recommends \
      clang libclang-rt-dev clang-format llvm libc6-dev make patch \
      ca-certificates libbz2-1.0 libffi8 liblzma5 libncursesw6 libreadline8t64 \
      libsqlite3-0 libssl3t64 libuuid1 zlib1g && \
    rm -rf /var/lib/apt/lists/*
# archive has 10.0.13
ADD https://snapshot.debian.org/file/a0eaa62f815efb2361d43b1e3f8011c17ad9123a /tmp/qemu-user.deb
RUN echo '6b6fea55551fbcc1eb30e146ad5abdfbb49f8fa8c5998016242126de4d7f80df  /tmp/qemu-user.deb' | sha256sum -c && \
    dpkg -i /tmp/qemu-user.deb && \
    rm /tmp/qemu-user.deb
COPY --from=python /usr/local/ /usr/local/
RUN ldconfig
# self-test
RUN export PYTHONDONTWRITEBYTECODE=1 && \
    echo 'int main(void) { return 0; }' > /tmp/a.c && \
    clang -fsanitize=address -o /tmp/a /tmp/a.c && \
    /tmp/a && \
    clang --version && \
    clang-format --version && \
    make --version && \
    patch --version && \
    qemu-riscv64 --version | grep -F 'version 10.0.11 ' && \
    python3 --version && \
    python3 -c 'import sys; assert sys.version_info[:2] == (3, 11)' && \
    python3 -c 'import bz2, ctypes, curses, lzma, readline, sqlite3, ssl, uuid, zlib' && \
    python3 -m venv /tmp/venv && \
    /tmp/venv/bin/python -m pip --version && \
    rm -r /tmp/a /tmp/a.c /tmp/venv
