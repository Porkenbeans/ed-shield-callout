# Kokoro model provenance

The portable release redistributes `kokoro-v1.0.onnx` and `voices-v1.0.bin`
without modifying their bytes. Source/model conversion release:

https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1

Original Kokoro-82M v1.0 model: hexgrad, published 2025-01-27.
The model card identifies its weights as Apache-2.0:

https://huggingface.co/hexgrad/Kokoro-82M

The complete Apache 2.0 license is in `APACHE-2.0.txt`. The manifest in each
portable bundle records the SHA-256 of the exact redistributed files. These
ONNX-format weights are not claimed to have the same digest as the original
PyTorch checkpoint. Bella (`af_bella`) is a supplied voice embedding, not a
custom voice clone created by this application.

Upstream credits: architecture by Li et al. (StyleTTS 2), training by @rzvzn,
and the Kokoro contributors. The model card acknowledges Koniwa (CC BY 3.0,
https://github.com/koniwa/koniwa) and SIWIS (CC BY 4.0,
https://datashare.ed.ac.uk/handle/10283/2353) in its training-data credits.
See the upstream model card for full model facts and acknowledgements.

The application does not fetch or play upstream demonstration audio.
