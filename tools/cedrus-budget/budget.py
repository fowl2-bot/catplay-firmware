#!/usr/bin/env python3
"""Estimate requested DMA bytes in the V853/E230 patched Cedrus driver.

Not a runtime CMA measurement, allocation guarantee, or throughput estimate.
All queue counts and negotiated dimensions are scenario inputs.
"""
import argparse
import json

PAGE = 4096
MIB = 1024 * 1024


def ceildiv(n, d):
    return (n + d - 1) // d


def align(n, d):
    return ceildiv(n, d) * d


def geometry(w, h):
    if not (16 <= w <= 2048 and 16 <= h <= 2048 and w % 2 == 0 and h % 2 == 0):
        raise ValueError("model requires even dimensions in 16..2048")
    return ceildiv(w, 16), ceildiv(h, 16)


def surface(w, h, rgba=False):
    geometry(w, h)
    return align(align(w * (4 if rgba else 1), 64 if rgba else 16)
                 * h * (2 if rgba else 3) // 2, PAGE)


def encoder(w, h, pictures, coded, rgba=False, shared=0):
    """E230 per-picture engine_buffer exists even for imported raw DMA-BUF."""
    x, y = geometry(w, h)
    if not 0 <= shared <= pictures:
        raise ValueError("invalid shared picture count")
    subpix = align((((x + 47) * 2 // 3) // 32 * 32 + align(x, 32) * 2)
                   * ((y * 16 + 72) // 8), PAGE)
    rec = align(align(x, 2) * 16 *
                (align(y + 1, 4) + align(ceildiv(y, 2), 4)) * 16, PAGE)
    qw, qh = align(w // 4, 16), align(h // 4 + 9, 8)
    aux = (align(qw * qh, PAGE)
           + align((align(qw // 16, 32) * 2 + ceildiv(qw // 16, 48) * 32)
                   * (qh // 8), PAGE)
           + align(w * h * 2, PAGE))
    coef = align(20 * y * align(x, 8), PAGE)
    return {
        "encoder_raw": (pictures - shared) * surface(w, h, rgba),
        "encoder_coded": coded * MIB,
        "encoder_reconstruction": pictures * rec,
        "encoder_subpixel": pictures * subpix,
        "encoder_e230_aux": pictures * aux,
        "encoder_e230_coef": pictures * coef,
        "encoder_context": ceildiv(x, 32) * PAGE
        + align(y * 8 * align(x, 4), PAGE) + align(align(w, 16) * 8, PAGE),
    }


def decoder(w, h, pictures, coded, coded_size, direct_8x8=True, frame_only=True):
    """Assume each capture buffer has been used (lazy mv_col allocated)."""
    x, y = geometry(w, h)
    if coded_size < 1024:
        raise ValueError("decoder coded buffer below source minimum")
    mv = x * y * 32 * (1 if direct_8x8 else 2) * (1 if frame_only else 2)
    return {
        "decoder_raw": pictures * surface(w, h),
        "decoder_coded": coded * align(coded_size, PAGE),
        "decoder_mv": pictures * align(mv, PAGE),
        "decoder_context": align(max(18 * PAGE + h * 128, 130 * 1024), PAGE)
        + 32 * 1024,
    }


def estimate(w, h, decoders, dp, dc, dsize, ep, ec, rgba=False, shared=0,
             decoder_width=None, decoder_height=None, direct_8x8=True,
             frame_only=True, extra_dma=0):
    # w/h are encoder output geometry. Both decoder contexts share the
    # separately specified input geometry for this scenario.
    dw = w if decoder_width is None else decoder_width
    dh = h if decoder_height is None else decoder_height
    geometry(dw, dh)
    geometry(w, h)
    if not all(0 <= n <= 64 for n in (dp, dc, ep, ec, shared)):
        raise ValueError("queue count outside 0..64")
    if decoders not in (0, 1, 2) or (decoders and (not dp or not dc)):
        raise ValueError("invalid decoder count or queue depth")
    if bool(ep) != bool(ec) or shared > ep or shared > decoders * dp:
        raise ValueError("invalid encoder/share depth")
    if shared and (rgba or not decoders or (dw, dh) != (w, h)):
        raise ValueError("share only identical linear NV12 surfaces")
    if extra_dma < 0:
        raise ValueError("negative additional DMA allocation")
    out = {}
    if extra_dma:
        out["extra_dma"] = align(extra_dma, PAGE)
    if ep:
        out.update(encoder(w, h, ep, ec, rgba, shared))
    if decoders:
        out.update({k: v * decoders for k, v in
                    decoder(dw, dh, dp, dc, dsize, direct_8x8, frame_only).items()})
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--width", type=int, required=True)
    p.add_argument("--height", type=int, required=True)
    p.add_argument("--decoders", type=int, default=0)
    p.add_argument("--decoder-pictures", type=int, default=4)
    p.add_argument("--decoder-coded", type=int, default=2)
    p.add_argument("--decoder-coded-kib", type=int, default=256)
    p.add_argument("--encoder-pictures", type=int, default=2)
    p.add_argument("--encoder-coded", type=int, default=2)
    p.add_argument("--rgba", action="store_true")
    p.add_argument("--shared", type=int, default=0,
                   help="encoder raw slots alias existing identical decoder NV12 allocations; not composition")
    p.add_argument("--decoder-width", type=int)
    p.add_argument("--decoder-height", type=int)
    p.add_argument("--no-direct-8x8", action="store_true")
    p.add_argument("--field-capable", action="store_true")
    p.add_argument("--extra-dma-kib", type=int, default=0,
                   help="additional estimated DMA allocations, e.g. compositor scratch")
    p.add_argument("--budget-mib", type=int, default=16)
    a = p.parse_args()
    try:
        if a.budget_mib <= 0:
            raise ValueError("budget must be positive")
        parts = estimate(a.width, a.height, a.decoders, a.decoder_pictures,
                         a.decoder_coded, a.decoder_coded_kib * 1024,
                         a.encoder_pictures, a.encoder_coded, a.rgba, a.shared,
                         a.decoder_width, a.decoder_height, not a.no_direct_8x8,
                         not a.field_capable, a.extra_dma_kib * 1024)
    except ValueError as e:
        p.error(str(e))
    total = sum(parts.values())
    print(json.dumps({"requested_dma_bytes": parts, "total_bytes": total,
                      "total_mib": round(total / MIB, 3),
                      "budget_mib": a.budget_mib,
                      "difference_mib": round(a.budget_mib - total / MIB, 3),
                      "warning": "Scenario estimate only; not observed CMA or proof of feasibility."},
                     indent=2))


if __name__ == "__main__":
    main()
