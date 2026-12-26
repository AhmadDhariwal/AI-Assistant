"""Remote access (ADR-0017). The gateway process ships only the modules listed in SHARED."""

# Deployed next to ai_assistant.gateway. They may import only the standard library and each other.
SHARED = ("channel", "clock", "constants", "limits", "permissions", "wire", "winpipe")
