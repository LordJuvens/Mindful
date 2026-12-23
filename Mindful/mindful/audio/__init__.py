"""
mindful.audio — Audio capture and transcription.

All audio work happens locally. Microphone input is captured via
``sounddevice``, transcribed with ``faster-whisper`` (tiny model by
default), and the resulting text is fed straight into the chat pipeline
exactly as if the user had typed it.

The only public entry point is :class:`mindful.audio.microphone.Microphone`.
"""
