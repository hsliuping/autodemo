"""TTS 读法规则测试：金融编号等长数字串逐字念。"""

from __future__ import annotations

import unittest

from autodemo.tts import split_digit_runs


class SplitDigitRunsTests(unittest.TestCase):
    def test_long_digit_runs_are_spaced(self) -> None:
        self.assertEqual(split_digit_runs("600001 这个股票编号"), "6 0 0 0 0 1 这个股票编号")
        self.assertEqual(split_digit_runs("000876.SZ 新希望"), "0 0 0 8 7 6 .SZ 新希望")

    def test_short_numbers_untouched(self) -> None:
        self.assertEqual(split_digit_runs("3 步完成"), "3 步完成")
        self.assertEqual(split_digit_runs("2026 年构建号 20261218"), "2 0 2 6 年构建号 2 0 2 6 1 2 1 8")

    def test_empty(self) -> None:
        self.assertEqual(split_digit_runs(""), "")


if __name__ == "__main__":
    unittest.main()
