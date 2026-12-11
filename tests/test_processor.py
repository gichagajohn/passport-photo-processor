import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from processor import BatchProcessor, ProcessingSettings


class BatchProcessorPipelineTests(unittest.TestCase):
    def test_png_input_gets_jpeg_extension_for_jpeg_output(self):
        from processor import _jpeg_output_path

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "output"
            output.mkdir()
            self.assertEqual(_jpeg_output_path(root / "portrait.png", output).name, "portrait.jpg")

    def test_jpeg_output_names_avoid_collisions(self):
        from processor import _jpeg_output_path

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "output"
            output.mkdir()
            (output / "portrait.jpg").write_bytes(b"existing")
            self.assertEqual(_jpeg_output_path(root / "portrait.png", output).name, "portrait_2.jpg")

    def test_process_single_runs_background_stage_before_face_detection(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_path = root / "portrait.jpg"
            output_dir = root / "output"
            output_dir.mkdir()

            settings = ProcessingSettings(
                input_dir=root,
                output_dir=output_dir,
                background="white",
            )
            processor = BatchProcessor(settings)
            detector = Mock()
            detector.detect_largest.return_value = None
            processor._face_detector = detector
            logger = Mock()

            with patch("processor.load_image_with_exif_rotation", return_value=Image.new("RGB", (40, 60))), patch(
                "processor.process_background", return_value=Image.new("RGB", (40, 60))
            ) as background_stage:
                status = processor.process_single(input_path, output_dir, logger)

            self.assertEqual(status, "skipped")
            background_stage.assert_called_once()
            self.assertEqual(background_stage.call_args.args[1], "white")
            detector.detect_largest.assert_called_once()


if __name__ == "__main__":
    unittest.main()
