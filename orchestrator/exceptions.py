"""Pipeline exception types."""


class PipelineError(Exception):
    """Base pipeline error."""

    def __init__(self, message: str, *, quality_gates: dict | None = None):
        super().__init__(message)
        self.quality_gates = quality_gates or {}


class VisionGateError(PipelineError):
    """Vision quality gate failed or PNG outputs missing."""


class SchemaValidationError(PipelineError):
    """LLM output failed JSON schema validation after retries."""


class PipelineCancelledError(PipelineError):
    """Job was cancelled by user."""
