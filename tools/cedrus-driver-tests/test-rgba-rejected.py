#!/usr/bin/env python3
"""Host-only check that the E230 encoder never accepts RGBA32 input (#1133).

Compiles the patched E230 format list with the shared picture-format
negotiation from the Bootlin port, so TRY_FMT/S_FMT of RGBA32 must come
back as NV12 before any buffer is allocated. No kernel build or device.
"""
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PORT = next((ROOT / "meta-sunxi").rglob("0002-media-cedrus-port-Bootlin-H264-encoder-to-V853.patch"))
V2 = next((ROOT / "meta-sunxi").rglob("0003-media-cedrus-add-v2-h264-encoder.patch"))


def patched(path):
    return "\n".join(line[1:] for line in path.read_text().splitlines()
                     if line.startswith(("+", " "))
                     and not line.startswith("+++"))


def extract(text, pattern, what):
    match = re.search(pattern, text, re.S | re.M)
    if not match:
        raise AssertionError(f"{what} missing; update this check")
    return match.group(0)


def main():
    port = patched(PORT)
    v2 = patched(V2)
    formats = extract(
        v2, r"^static const struct cedrus_format cedrus_enc_v2_formats\[\] = \{.*?^\};",
        "E230 format list")
    functions = "\n".join(extract(port, rf"^{head}.*?^\}}", head) for head in (
        r"unsigned int cedrus_proc_format_find_first\(",
        r"static bool cedrus_proc_format_check\(",
        r"int cedrus_proc_format_picture_prepare\(",
    ))
    extract(v2, r"\.formats = cedrus_enc_v2_formats,", "E230 format list wiring")
    source = r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define ENODEV 19
#define WARN_ON(x) (x)
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define CEDRUS_FORMAT_TYPE_PICTURE 1
#define V4L2_PIX_FMT_NV12 0x3231564eu
#define V4L2_PIX_FMT_RGBA32 0x34324241u
struct cedrus_format { unsigned int pixelformat, type; };
struct v4l2_pix_format { unsigned int pixelformat; };
struct v4l2_format { struct { struct v4l2_pix_format pix; } fmt; };
struct cedrus_context;
struct cedrus_ops {
    int (*format_picture_prepare)(struct cedrus_context *, struct v4l2_format *);
};
struct cedrus_proc {
    const struct cedrus_format *formats;
    unsigned int formats_count;
    const struct cedrus_ops *ops;
};
struct cedrus_context { struct cedrus_proc *proc; };
""" + formats + "\n" + functions.replace(
        "struct cedrus_format *format =", "const struct cedrus_format *format =") + r"""
static unsigned int prepared;
static int prepare(struct cedrus_context *ctx, struct v4l2_format *format)
{
    (void)ctx;
    prepared = format->fmt.pix.pixelformat;
    return 0;
}
int main(void)
{
    const struct cedrus_ops ops = { prepare };
    struct cedrus_proc proc = { cedrus_enc_v2_formats,
                                ARRAY_SIZE(cedrus_enc_v2_formats), &ops };
    struct cedrus_context ctx = { &proc };
    const unsigned int requested[] = { V4L2_PIX_FMT_RGBA32, V4L2_PIX_FMT_NV12 };

    assert(!cedrus_proc_format_check(&proc, V4L2_PIX_FMT_RGBA32,
                                     CEDRUS_FORMAT_TYPE_PICTURE));
    for (size_t i = 0; i < ARRAY_SIZE(requested); i++) {
        struct v4l2_format format = { { { requested[i] } } };

        prepared = 0;
        assert(!cedrus_proc_format_picture_prepare(&ctx, &format));
        assert(format.fmt.pix.pixelformat == V4L2_PIX_FMT_NV12);
        assert(prepared == V4L2_PIX_FMT_NV12);
    }
    return 0;
}
"""
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / "rgba-rejected"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c",
                        "-", "-o", str(binary)], input=source, text=True, check=True)
        subprocess.run([str(binary)], check=True)
    print("PASS E230 rejects RGBA32: negotiation substitutes NV12")


if __name__ == "__main__":
    main()
