# UPAI third-party notices

## VoiceStudio

The UPAI package contains a FastAPI adapter and a Docker Compose service
configuration. It does not contain the VoiceStudio application source; Compose
downloads the image matching the supplied `0.6.2-beta.1` source archive.
VoiceStudio's application code is licensed under AGPL-3.0. Its model weights,
tokenizers and other assets have separate terms.

The supplied VoiceStudio license notice says commercial use of the application
code is permitted under AGPL-3.0. It also requires source to be offered to users
when a modified version is made available to them over a network. UPAI uses the
unmodified upstream container and calls its API through a separate adapter.
Check the full license and notice before changing or redistributing that service.

The default `k2-fsa/OmniVoice` model weights are marked CC-BY-NC. If UPAI is
used commercially, do not use those weights unless the required commercial
permission has been obtained. Review the terms for each model selected in
VoiceStudio; acceptance in its interface does not grant commercial rights.

- [VoiceStudio license and commercial-use notice](https://github.com/debpalash/VoiceStudio/blob/main/LICENSE-NOTICE.md)
- [OmniVoice model card and license](https://huggingface.co/k2-fsa/OmniVoice)

## AudioGPT

The supplied AudioGPT archive has a zero-byte `LICENSE` file. Its run script
requires an OpenAI API key, and its launcher binds Gradio to all interfaces
with public sharing enabled. The code is not included in UPAI. The upstream
demo states that it is for non-commercial use.

- [AudioGPT repository license file](https://github.com/AIGC-Audio/AudioGPT/blob/main/LICENSE)
- [AudioGPT demo source and usage notice](https://huggingface.co/spaces/AIGC-Audio/AudioGPT/blob/main/app.py)

## Video and audio providers

Kling, Runway, Veo and Luma are called through their configured services. Their
API credentials and provider terms remain the operator's responsibility. UPAI
does not embed provider credentials or grant rights to provider models or
generated media.
