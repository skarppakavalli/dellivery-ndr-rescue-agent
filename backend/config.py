from typing import Self

from pydantic import Field, HttpUrl, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_ignore_empty=True, hide_input_in_errors=True
    )

    test_database_url: SecretStr | None = None
    encryption_key: SecretStr | None = None
    polling_enabled: bool = False
    database_url: SecretStr | None = None
    tms_base_url: HttpUrl = HttpUrl("https://d2fx6o52qv8n2b.cloudfront.net")
    tms_connect_seconds: PositiveInt = 5
    tms_timeout_seconds: PositiveInt = 15
    tms_attempts: int = Field(default=3, ge=1, le=10)
    tms_api_key: SecretStr | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    eval_enabled: bool = False
    reminder_delay_minutes: PositiveInt = 60
    escalation_delay_minutes: PositiveInt = 120
    poll_interval_seconds: PositiveInt = 60
    tms_rate_limit_per_minute: int = Field(default=30, ge=1, le=30)

    @model_validator(mode="after")
    def check_delays(self) -> Self:
        if self.escalation_delay_minutes <= self.reminder_delay_minutes:
            raise ValueError("Escalation must follow the reminder")
        return self
