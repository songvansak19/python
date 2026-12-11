import argparse
from collections import deque
from pathlib import Path
import sys

import cv2
import numpy as np

from model import (
    DEFAULT_WEIGHTS_PATH,
    get_or_train_weights,
    predict_digit,
    train_model,
)


def preprocess_roi(
    roi_bgr: np.ndarray,
    invert: bool = False,
) -> tuple[np.ndarray | None, np.ndarray]:
  """Convert a BGR ROI crop into a centered, MNIST-style 28x28 float32 image."""
  empty_preview = np.zeros((28, 28), dtype=np.float32)

  if roi_bgr.size == 0:
    return None, empty_preview

  gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
  blurred = cv2.GaussianBlur(gray, (5, 5), 0)
  if invert:
    blurred = 255 - blurred

  binary = cv2.adaptiveThreshold(
      blurred,
      255,
      cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
      cv2.THRESH_BINARY_INV,
      21,
      10,
  )

  # Clear ROI border pixels to suppress box-edge or shadow artifacts.
  border = 6
  if binary.shape[0] > 2 * border and binary.shape[1] > 2 * border:
    binary[:border, :] = 0
    binary[-border:, :] = 0
    binary[:, :border] = 0
    binary[:, -border:] = 0

  kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
  binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
  binary = cv2.dilate(binary, kernel, iterations=1)

  # Guard against covered camera or solid background flooding the ROI.
  fg_fraction = np.count_nonzero(binary) / float(binary.size)
  if fg_fraction > 0.65:
    return None, empty_preview

  contours, _ = cv2.findContours(
      binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
  )
  valid_boxes = []
  for cnt in contours:
    x, y, w, h = cv2.boundingRect(cnt)
    area = cv2.contourArea(cnt)
    if area >= 80 and h >= 15:
      valid_boxes.append((x, y, x + w, y + h))

  if not valid_boxes:
    return None, empty_preview

  x1 = min(b[0] for b in valid_boxes)
  y1 = min(b[1] for b in valid_boxes)
  x2 = max(b[2] for b in valid_boxes)
  y2 = max(b[3] for b in valid_boxes)

  crop = binary[y1:y2, x1:x2]
  ch, cw = crop.shape
  if ch == 0 or cw == 0:
    return None, empty_preview

  scale = 20.0 / max(cw, ch)
  new_w = max(1, min(20, int(round(cw * scale))))
  new_h = max(1, min(20, int(round(ch * scale))))
  interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
  resized = cv2.resize(crop, (new_w, new_h), interpolation=interp)

  canvas = np.zeros((28, 28), dtype=np.uint8)
  x_off = (28 - new_w) // 2
  y_off = (28 - new_h) // 2
  canvas[y_off : y_off + new_h, x_off : x_off + new_w] = resized

  moments = cv2.moments(canvas)
  if moments["m00"] > 0:
    cx = moments["m10"] / moments["m00"]
    cy = moments["m01"] / moments["m00"]
    shift_x = 14.0 - cx
    shift_y = 14.0 - cy
    transform = np.array(
        [[1.0, 0.0, shift_x], [0.0, 1.0, shift_y]], dtype=np.float32
    )
    canvas = cv2.warpAffine(
        canvas,
        transform,
        (28, 28),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )

  normalized = canvas.astype(np.float32) / 255.0
  return normalized, normalized


def draw_hud(
    frame: np.ndarray,
    roi_rect: tuple[int, int, int, int],
    preview_28x28: np.ndarray,
    digit: int | None,
    confidence: float,
    invert: bool,
    has_digit: bool,
    confidence_threshold: float,
) -> np.ndarray:
  """Render ROI target box, prediction banner, confidence bar, and 28x28 inset."""
  out = frame.copy()
  h, w = out.shape[:2]
  x1, y1, x2, y2 = roi_rect

  if not has_digit:
    box_color = (180, 180, 180)
  elif confidence >= confidence_threshold:
    box_color = (60, 220, 90)
  else:
    box_color = (40, 210, 240)

  cv2.rectangle(out, (x1, y1), (x2, y2), box_color, 2)

  # Top banner
  banner_h = 84
  overlay = out.copy()
  cv2.rectangle(overlay, (0, 0), (w, banner_h), (20, 20, 20), -1)
  cv2.addWeighted(overlay, 0.78, out, 0.22, 0, out)

  if not has_digit or digit is None:
    title = "Show a digit inside the box"
    title_color = (220, 220, 220)
    bar_pct = 0.0
  elif confidence < confidence_threshold:
    title = f"Low confidence: {digit}?  ({confidence * 100:.1f}%)"
    title_color = (40, 210, 240)
    bar_pct = confidence
  else:
    title = f"Digit: {digit}  ({confidence * 100:.1f}%)"
    title_color = (60, 220, 90)
    bar_pct = confidence

  cv2.putText(
      out,
      title,
      (16, 32),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.85,
      title_color,
      2,
      cv2.LINE_AA,
  )

  # Confidence bar
  bar_x, bar_y, bar_w, bar_h = 16, 46, 220, 12
  cv2.rectangle(
      out, (bar_x, bar_y), (bar_x + bar_w, bar_y + bar_h), (80, 80, 80), -1
  )
  fill_w = int(bar_w * max(0.0, min(1.0, bar_pct)))
  if fill_w > 0:
    cv2.rectangle(
        out, (bar_x, bar_y), (bar_x + fill_w, bar_y + bar_h), box_color, -1
    )
  cv2.rectangle(
      out, (bar_x, bar_y), (bar_x + bar_w, bar_y + bar_h), (180, 180, 180), 1
  )

  mode_label = "Mode: Light on Dark" if invert else "Mode: Dark on Light"
  cv2.putText(
      out,
      mode_label,
      (16, 75),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.48,
      (200, 200, 200),
      1,
      cv2.LINE_AA,
  )

  # 28x28 model-view inset in top-right corner
  inset_size = 112
  margin = 14
  if w > inset_size + 2 * margin and h > inset_size + 40:
    preview_u8 = np.clip(preview_28x28 * 255.0, 0, 255).astype(np.uint8)
    preview_big = cv2.resize(
        preview_u8, (inset_size, inset_size), interpolation=cv2.INTER_NEAREST
    )
    preview_bgr = cv2.cvtColor(preview_big, cv2.COLOR_GRAY2BGR)
    ix1 = w - inset_size - margin
    iy1 = margin
    out[iy1 : iy1 + inset_size, ix1 : ix1 + inset_size] = preview_bgr
    cv2.rectangle(
        out,
        (ix1 - 1, iy1 - 1),
        (ix1 + inset_size, iy1 + inset_size),
        (255, 255, 255),
        1,
    )
    cv2.putText(
        out,
        "Model View",
        (ix1 + 14, iy1 + inset_size + 18),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (230, 230, 230),
        1,
        cv2.LINE_AA,
    )

  # Bottom control hint bar
  footer_h = 30
  if h > banner_h + footer_h:
    footer_overlay = out.copy()
    cv2.rectangle(footer_overlay, (0, h - footer_h), (w, h), (20, 20, 20), -1)
    cv2.addWeighted(footer_overlay, 0.78, out, 0.22, 0, out)
    cv2.putText(
        out,
        "q / ESC: Quit   |   i: Invert ink/background",
        (16, h - 10),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (210, 210, 210),
        1,
        cv2.LINE_AA,
    )

  return out


def run_camera(
    camera_index: int = 0,
    weights_path: Path = DEFAULT_WEIGHTS_PATH,
    confidence_threshold: float = 0.60,
    smooth_frames: int = 5,
    retrain: bool = False,
) -> None:
  """Run real-time handwritten digit detection from the webcam."""
  weights = (
      train_model(weights_path=weights_path)
      if retrain
      else get_or_train_weights(weights_path=weights_path)
  )

  cap = cv2.VideoCapture(camera_index)
  if not cap.isOpened():
    print(
        f"Error: Could not open camera index {camera_index}.",
        file=sys.stderr,
    )
    sys.exit(1)

  cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
  cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)

  prob_history: deque[np.ndarray] = deque(maxlen=smooth_frames)
  invert = False
  window_name = "Handwritten Digit Detector"
  cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
  cv2.resizeWindow(window_name, 1280, 720)

  try:
    while True:
      ok, frame = cap.read()
      if not ok:
        print("Warning: Failed to read frame from camera.", file=sys.stderr)
        break

      fh, fw = frame.shape[:2]
      roi_size = min(360, max(120, int(min(fh, fw) * 0.5)))
      x1 = (fw - roi_size) // 2
      y1 = (fh - roi_size) // 2
      x2 = x1 + roi_size
      y2 = y1 + roi_size

      roi_bgr = frame[y1:y2, x1:x2]
      processed, preview = preprocess_roi(roi_bgr, invert=invert)

      if processed is not None:
        _, _, probs = predict_digit(processed, weights)
        prob_history.append(probs)
        avg_probs = np.mean(prob_history, axis=0)
        digit = int(np.argmax(avg_probs))
        conf = float(avg_probs[digit])
        has_digit = True
      else:
        prob_history.clear()
        digit = None
        conf = 0.0
        has_digit = False

      hud_frame = draw_hud(
          frame,
          (x1, y1, x2, y2),
          preview,
          digit,
          conf,
          invert,
          has_digit,
          confidence_threshold,
      )
      cv2.imshow(window_name, hud_frame)

      key = cv2.waitKey(1) & 0xFF
      if key in (ord("q"), 27):
        break
      if key == ord("i"):
        invert = not invert
        prob_history.clear()
  finally:
    cap.release()
    cv2.destroyAllWindows()


def main() -> None:
  parser = argparse.ArgumentParser(
      description="Real-time webcam handwritten digit detector."
  )
  parser.add_argument(
      "--camera",
      type=int,
      default=0,
      help="OpenCV camera device index (default: 0).",
  )
  parser.add_argument(
      "--retrain",
      action="store_true",
      help="Force retraining the MNIST model before starting the camera.",
  )
  parser.add_argument(
      "--threshold",
      type=float,
      default=0.60,
      help="Confidence threshold for green detection status (default: 0.60).",
  )
  args = parser.parse_args()

  run_camera(
      camera_index=args.camera,
      confidence_threshold=args.threshold,
      retrain=args.retrain,
  )


if __name__ == "__main__":
  main()
