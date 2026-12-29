import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import scan_object


def probe(width, height):
    return SimpleNamespace(returncode=0, stdout=json.dumps({"streams": [
        {"codec_type": "video", "width": width, "height": height},
    ]}))


class ScanObjectTest(unittest.TestCase):
    @patch("scan_object.command")
    def test_unknown_png_dimensions_use_bounded_decoder(self, command):
        for code, expected in ((0, "clean"), (1, "decode-failed"), (2, "media-policy"), (3, "scan-error")):
            with self.subTest(code=code):
                command.reset_mock()
                command.side_effect = [probe(0, 0), SimpleNamespace(returncode=code)]
                self.assertEqual(scan_object.decode("image/png"), expected)
                command.assert_called_with(
                    [scan_object.PNG_VALIDATOR, str(scan_object.OBJECT), "40000000", "134217728"], 115
                )

    @patch("scan_object.command")
    def test_existing_decoder_still_enforces_other_formats_and_dimensions(self, command):
        command.return_value = probe(0, 0)
        self.assertEqual(scan_object.decode("video/mp4"), "media-policy")
        command.assert_called_once()
        command.reset_mock()
        command.return_value = probe(10000, 10000)
        self.assertEqual(scan_object.decode("image/png"), "media-policy")
        command.assert_called_once()
        command.side_effect = [probe(32, 32), SimpleNamespace(returncode=0, stdout="frame=1\nprogress=end\n")]
        self.assertEqual(scan_object.decode("image/png"), "clean")
        self.assertEqual(command.call_args.args[0][0], "ffmpeg")

    @patch("scan_object.decode")
    @patch("scan_object.scan")
    @patch("scan_object.command")
    def test_mime_and_original_scan_still_gate_decoding(self, command, scan, decode):
        command.return_value = SimpleNamespace(returncode=0, stdout="image/apng\n")
        self.assertEqual(scan_object.check("image/png"), "mime-mismatch")
        scan.assert_not_called()
        decode.assert_not_called()
        command.return_value = SimpleNamespace(returncode=0, stdout="image/png\n")
        scan.return_value = {"signature_age_warning": False, "reason": "incomplete"}
        self.assertEqual(scan_object.check("image/png"), "incomplete")
        scan.assert_called_once_with(scan_object.OBJECT)
        decode.assert_not_called()


if __name__ == "__main__":
    unittest.main()
