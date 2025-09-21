# backend/models.py
from pydantic import BaseModel, EmailStr
from typing import Optional


class StudentCreate(BaseModel):
    name: str
    student_id: str
    department: str
    email: EmailStr


class StudentUpdate(BaseModel):
    field: str
    value: str


class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    message: str


class StudentOut(BaseModel):
    name: str
    student_id: str
    department: str
    email: EmailStr
    created_at: Optional[str] = None
    last_active: Optional[str] = None
    _id: Optional[str] = None


class NotifyEmailRequest(BaseModel):
    student_id: str
    message: str
