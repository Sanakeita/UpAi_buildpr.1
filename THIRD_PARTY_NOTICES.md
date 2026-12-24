# UPAI third-party notices

## VoiceStudio

The UPAI ZIP contains the supplied VoiceStudio `0.6.2-beta.1` source in
`vendor/voicestudio-source`. Docker Compose builds that source with its upstream
`deploy/Dockerfile`. The application source is licensed under AGPL-3.0; the
upstream `LICENSE`, `LICENSE-NOTICE.md` and other notices are retained. Its
model weights, tokenizers and other assets have separate terms.

The supplied VoiceStudio license notice says commercial use of the application
code is permitted under AGPL-3.0. It also requires source to be offered to users
when a modified version is made available to them over a network. UPAI keeps the
upstream service in a separate container and calls its API through a separate
adapter. Check the full license and notice before changing or redistributing
that service.

The default `k2-fsa/OmniVoice` model weights are marked CC-BY-NC. If UPAI is
used commercially, do not use those weights unless the required commercial
permission has been obtained. Review the terms for each model selected in
VoiceStudio; acceptance in its interface does not grant commercial rights.

- [VoiceStudio license and commercial-use notice](https://github.com/debpalash/VoiceStudio/blob/main/LICENSE-NOTICE.md)
- [OmniVoice model card and license](https://huggingface.co/k2-fsa/OmniVoice)

## AudioGPT

The source from the supplied archive is retained in `vendor/audiogpt-source`.
Its root `LICENSE` file is empty. The project README describes the demo as
open source, but the archive does not include a root license that grants
redistribution rights. Its launcher requires Python 3.8, two CUDA devices and
an OpenAI API key, downloads model weights, then starts Gradio with public
sharing enabled. UPAI does not import or launch this demo; application audio
requests use the VoiceStudio adapter. The upstream demo states that it is for
non-commercial use. Review the source and each model's terms before enabling
or redistributing it.

- [AudioGPT repository license file](https://github.com/AIGC-Audio/AudioGPT/blob/main/LICENSE)
- [AudioGPT demo source and usage notice](https://huggingface.co/spaces/AIGC-Audio/AudioGPT/blob/main/app.py)

## Video and audio providers

Kling, Runway, Veo and Luma are called through their configured services. Their
API credentials and provider terms remain the operator's responsibility. UPAI
does not embed provider credentials or grant rights to provider models or
generated media.
