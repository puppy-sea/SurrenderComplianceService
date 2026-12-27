from dataclasses import dataclass, field
from enum import Enum

class SensitivityLevel(str, Enum):
    NONE = "none"
    MASKED = "masked"
    SENSITIVE = "sensitive"

class ProviderType(str, Enum):
    CLOUD = "cloud"
    LOCAL = "local"

@dataclass
class RouteTarget:
    provider_name: str
    provider_type: ProviderType
    model_name: str
    config: dict = field(default_factory=dict)
    priority: int = 1

@dataclass
class ChatResult:
    text: str
    usage: dict = field(default_factory=dict)
    model: str = ""
    provider: str = ""
    finish_reason: str = ""
    latency_ms: float = 0.0
    retry_count: int = 0
