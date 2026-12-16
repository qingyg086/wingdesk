from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{1,80}$"


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(max_length=8000)
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    confirm: StrictBool | None = None
    operation_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")

    @model_validator(mode="after")
    def check_confirmation(self):
        if self.confirm is not None and self.operation_id is None:
            raise ValueError("确认操作需要操作编号")
        if self.confirm is None and not self.query.strip():
            raise ValueError("请输入消息")
        return self
