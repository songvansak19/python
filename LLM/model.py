from pathlib import Path

import numpy as np
from sklearn.datasets import fetch_openml

DEFAULT_WEIGHTS_PATH = Path(__file__).with_name("mnist_weights.npz")


def softmax(Z: np.ndarray) -> np.ndarray:
  """Compute row-wise softmax probabilities in a numerically stable way."""
  exp_Z = np.exp(Z - np.max(Z, axis=1, keepdims=True))
  return exp_Z / np.sum(exp_Z, axis=1, keepdims=True)


def forward(
    X: np.ndarray,
    W1: np.ndarray,
    B1: np.ndarray,
    W2: np.ndarray,
    B2: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
  """Run a forward pass through the 2-layer ReLU + Softmax network."""
  Z1 = np.dot(X, W1) + B1
  A1 = np.maximum(0, Z1)
  Z2 = np.dot(A1, W2) + B2
  Y_pred = softmax(Z2)
  return Z1, A1, Y_pred


def save_weights(
    weights: dict[str, np.ndarray],
    path: Path | str = DEFAULT_WEIGHTS_PATH,
) -> None:
  """Save model parameters to a compressed NumPy .npz archive."""
  np.savez(
      path,
      W1=weights["W1"],
      B1=weights["B1"],
      W2=weights["W2"],
      B2=weights["B2"],
  )


def load_weights(
    path: Path | str = DEFAULT_WEIGHTS_PATH,
) -> dict[str, np.ndarray]:
  """Load model parameters from a .npz archive."""
  with np.load(path) as data:
    return {key: data[key] for key in ("W1", "B1", "W2", "B2")}


def train_model(
    weights_path: Path | str = DEFAULT_WEIGHTS_PATH,
    epochs: int = 20,
    batch_size: int = 128,
    learning_rate: float = 0.1,
    seed: int = 42,
) -> dict[str, np.ndarray]:
  """Train the 2-layer MLP on the full 60,000-sample MNIST training set."""
  rng = np.random.default_rng(seed)

  print("Loading MNIST dataset...")
  mnist = fetch_openml("mnist_784", version=1, as_frame=False)

  X_all = mnist.data.astype(np.float32) / 255.0
  y_all = mnist.target.astype(int)

  X_train, y_train_labels = X_all[:60000], y_all[:60000]
  X_test, y_test_labels = X_all[60000:], y_all[60000:]

  Y_train = np.zeros((len(y_train_labels), 10), dtype=np.float32)
  Y_train[np.arange(len(y_train_labels)), y_train_labels] = 1.0

  n_input = 784
  n_hidden = 128
  n_output = 10

  W1 = (
      rng.standard_normal((n_input, n_hidden), dtype=np.float32)
      * np.sqrt(2.0 / n_input)
  ).astype(np.float32)
  B1 = np.zeros((1, n_hidden), dtype=np.float32)

  W2 = (
      rng.standard_normal((n_hidden, n_output), dtype=np.float32)
      * np.sqrt(2.0 / n_hidden)
  ).astype(np.float32)
  B2 = np.zeros((1, n_output), dtype=np.float32)

  n_samples = len(X_train)
  print("Training neural network...")

  for epoch in range(1, epochs + 1):
    perm = rng.permutation(n_samples)
    X_shuffled = X_train[perm]
    Y_shuffled = Y_train[perm]

    for start in range(0, n_samples, batch_size):
      X_batch = X_shuffled[start : start + batch_size]
      Y_batch = Y_shuffled[start : start + batch_size]
      m = len(X_batch)

      Z1, A1, Y_pred = forward(X_batch, W1, B1, W2, B2)

      dZ2 = (Y_pred - Y_batch) / m
      dW2 = np.dot(A1.T, dZ2)
      dB2 = np.sum(dZ2, axis=0, keepdims=True)

      dA1 = np.dot(dZ2, W2.T)
      dZ1 = dA1 * (Z1 > 0).astype(np.float32)
      dW1 = np.dot(X_batch.T, dZ1)
      dB1 = np.sum(dZ1, axis=0, keepdims=True)

      W2 -= learning_rate * dW2
      B2 -= learning_rate * dB2
      W1 -= learning_rate * dW1
      B1 -= learning_rate * dB1

    if epoch == 1 or epoch % 5 == 0 or epoch == epochs:
      _, _, train_pred = forward(X_train, W1, B1, W2, B2)
      loss = -np.mean(np.sum(Y_train * np.log(train_pred + 1e-8), axis=1))
      train_acc = np.mean(np.argmax(train_pred, axis=1) == y_train_labels) * 100
      print(
          f"Epoch {epoch:2d}/{epochs} | Loss: {loss:.4f} | "
          f"Train Accuracy: {train_acc:.2f}%"
      )

  _, _, Y_test_pred = forward(X_test, W1, B1, W2, B2)
  test_accuracy = np.mean(np.argmax(Y_test_pred, axis=1) == y_test_labels) * 100
  print(f"\nFinal Test Accuracy: {test_accuracy:.2f}%")

  weights = {"W1": W1, "B1": B1, "W2": W2, "B2": B2}
  save_weights(weights, weights_path)
  print(f"Saved weights to {weights_path}")
  return weights


def get_or_train_weights(
    weights_path: Path | str = DEFAULT_WEIGHTS_PATH,
) -> dict[str, np.ndarray]:
  """Load saved weights if available, otherwise train and save them."""
  path = Path(weights_path)
  if path.exists():
    return load_weights(path)
  return train_model(weights_path=path)


def predict_digit(
    image: np.ndarray,
    weights: dict[str, np.ndarray],
) -> tuple[int, float, np.ndarray]:
  """Predict a single digit (0-9) from a 28x28 or 784-element image."""
  arr = np.asarray(image, dtype=np.float32)
  if arr.size != 784:
    raise ValueError(f"Expected 784 pixels (28x28), got shape {arr.shape}")
  if arr.max() > 1.0:
    arr = arr / 255.0
  arr = arr.reshape(1, 784)

  _, _, Y_pred = forward(
      arr, weights["W1"], weights["B1"], weights["W2"], weights["B2"]
  )
  probs = Y_pred[0]
  predicted_digit = int(np.argmax(probs))
  confidence = float(probs[predicted_digit])
  return predicted_digit, confidence, probs


if __name__ == "__main__":
  train_model()
