#!/usr/bin/env python3
import unittest
from budget import MIB, PAGE, decoder, encoder, estimate, surface


class BudgetTests(unittest.TestCase):
    def test_surface_geometry(self):
        self.assertEqual(surface(800, 480), 577536)
        self.assertEqual(surface(800, 480, True), 1536000)
        self.assertEqual(surface(320, 240), 118784)

    def test_fixed_coded_and_context(self):
        x = encoder(320, 240, 4, 4)
        self.assertEqual(x["encoder_coded"], 4 * MIB)
        self.assertEqual(x["encoder_context"], 4 * PAGE)
        self.assertEqual(x["encoder_e230_coef"], 4 * 8192)

    def test_live_candidate5_dma_budget(self):
        # PR592 adds one page for MB-RC; compare requested DMA, not MemAvailable.
        for w, h, rgba, kib in ((800, 480, False, 6084),
                                 (800, 480, True, 7956),
                                 (1280, 720, False, 11628)):
            self.assertEqual(sum(encoder(w, h, 2, 2, rgba=rgba).values()),
                             kib * 1024)

    def test_stock_qsub_padding_floor(self):
        # At dashboard size the existing page-rounded regions suffice.
        self.assertEqual(encoder(800, 480, 2, 2)["encoder_e230_aux"],
                         2 * (28672 + 4096 + 770048))
        # At 720p the vendor qinfo request is 4256 bytes, not 4096.
        self.assertEqual(encoder(1280, 720, 2, 2)["encoder_e230_aux"],
                         2 * (61440 + 8192 + 1843200))

    def test_shared_only_removes_raw_allocation(self):
        base = encoder(800, 480, 2, 2)
        shared = encoder(800, 480, 2, 2, shared=2)
        self.assertEqual(base["encoder_raw"], 2 * surface(800, 480))
        self.assertEqual(shared["encoder_raw"], 0)
        for name in base:
            if name != "encoder_raw":
                self.assertEqual(base[name], shared[name])

    def test_decoder_mv_flags(self):
        a = decoder(800, 480, 4, 2, 256 * 1024)
        b = decoder(800, 480, 4, 2, 256 * 1024, False, False)
        self.assertGreater(b["decoder_mv"], a["decoder_mv"])
        self.assertEqual(a["decoder_context"], 164 * 1024)
        self.assertEqual(a["decoder_coded"], 512 * 1024)

    def test_context_count(self):
        a = estimate(800, 480, 1, 4, 2, 256 * 1024, 2, 2)
        b = estimate(800, 480, 2, 4, 2, 256 * 1024, 2, 2)
        for key in a:
            self.assertEqual(b[key], a[key] * (2 if key.startswith("decoder") else 1))

    def test_mixed_geometry_and_extra_dma(self):
        base = estimate(800, 480, 2, 4, 2, 262144, 2, 2)
        mixed = estimate(800, 480, 2, 4, 2, 262144, 2, 2,
                         decoder_width=400, decoder_height=480, extra_dma=1)
        self.assertEqual(mixed["decoder_raw"], 8 * surface(400, 480))
        self.assertEqual(mixed["extra_dma"], PAGE)
        self.assertEqual(mixed["encoder_raw"], base["encoder_raw"])
        self.assertLess(sum(mixed.values()), sum(base.values()))
        with self.assertRaises(ValueError):
            estimate(800, 480, 1, 4, 2, 262144, 2, 2, shared=1,
                     decoder_width=400)

    def test_driver_dimension_steps_and_linear_stride(self):
        for w, h in ((642, 480), (640, 481), (1920, 1080), (799, 480)):
            with self.assertRaises(ValueError):
                decoder(w, h, 4, 2, 262144)
            with self.assertRaises(ValueError):
                encoder(w, h, 2, 2)
        # Explicit negotiated macroblock width (not the unaligned request).
        self.assertEqual(surface(656, 480), 475136)
        self.assertEqual(surface(656, 480, stride=672), 487424)
        self.assertEqual(decoder(656, 480, 4, 2, 262144, stride=672)["decoder_raw"],
                         4 * 487424)
        # Linear chroma is not rounded to 64 rows, unlike tiled NV12_32L32.
        self.assertEqual(surface(800, 480), 577536)
        with self.assertRaises(ValueError):
            surface(656, 480, stride=650)
        with self.assertRaises(ValueError):
            estimate(800, 480, 1, 4, 2, 262144, 2, 2, shared=1,
                     decoder_stride=832)

    def test_direct_queue_validation(self):
        for pictures, coded in ((-1, 2), (2, -1), (0, 2), (65, 2), (2, 0), (2, 65)):
            with self.assertRaises(ValueError):
                decoder(800, 480, pictures, coded, 262144)
            with self.assertRaises(ValueError):
                encoder(800, 480, pictures, coded)
        for size in (-1, 0, 1023, 2**32):
            with self.assertRaises(ValueError):
                decoder(800, 480, 4, 2, size)

    def test_invalid_share_and_geometry(self):
        for kwargs in ({"rgba": True, "shared": 1}, {"shared": 3}):
            with self.assertRaises(ValueError):
                estimate(800, 480, 1, 4, 2, 262144, 2, 2, **kwargs)
        with self.assertRaises(ValueError):
            surface(799, 480)


if __name__ == "__main__":
    unittest.main()
