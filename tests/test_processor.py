import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from processor import BatchProcessor, ProcessingSettings


class BatchProcessorPipelineTests(unittest.TestCase):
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
