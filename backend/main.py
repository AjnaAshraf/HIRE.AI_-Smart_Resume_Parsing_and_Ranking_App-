from fastapi import FastAPI, File, UploadFile, HTTPException, Depends
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, Integer, String, Float
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from typing import List
import shutil
import pdfplumber
import os
import re
import PyPDF2
import spacy

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DATABASE_URL = "sqlite:///./resumes.db"
Base = declarative_base()
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

UPLOAD_DIR = "uploaded_resumes"
os.makedirs(UPLOAD_DIR, exist_ok=True)

class Resume(Base):
    __tablename__ = "resumes"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    phone = Column(String)
    email = Column(String)
    qualification = Column(String)
    skills = Column(String)
    experience = Column(Integer)
    file_path = Column(String)
    score = Column(Float, default=0.0)

Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class Criteria(BaseModel):
    qualification: str
    skills: str
    experience: int
    resumes_selected: int

nlp = spacy.load("en_core_web_sm")

QUALIFICATION_PATTERN = re.compile(
    r'\b(Bachelor|Master|PhD|Diploma|Associate|B\.?Tech|M\.?Tech|B\.?E|M\.?E|MBA|B\.?Sc|M\.?Sc|BBA|BCA|MCA)\b',
    re.IGNORECASE
)

SKILL_DICTIONARY = [
    "Python", "Java", "Flutter", "SQL", "Django", "FastAPI",
    "Recruitment", "Payroll", "Employee Relations", "Compliance Management",
    "SEO", "Digital Marketing", "Social Media", "Content Marketing",
    "Communication", "Leadership", "Problem Solving", "Team Management"
]

JOB_TITLE_PATTERN = re.compile(
    r'\b(Supervisor|Manager|Team Lead|HR Manager|Software Engineer|Marketing Manager|Operations Manager)\b',
    re.IGNORECASE
)

def extract_name(text):
    lines = text.split("\n")

    # 1. Header-based detection for names (common resume sections)
    name_headers = ["Name", "Full Name", "Candidate Name"]
    for line in lines[:15]:
        for header in name_headers:
            if header.lower() in line.lower() and ":" in line:
                name_candidate = line.split(":")[-1].strip()
                if 2 <= len(name_candidate.split()) <= 5:
                    return name_candidate

    # 2. Simple regex to capture capitalized names (John Doe, Aisha Khan)
    name_pattern = re.compile(r'\b([A-Z][a-z]+(?:\s[A-Z][a-z]+)+)\b')
    for line in lines[:10]:
        match = name_pattern.search(line.strip())
        if match:
            return match.group(0)

    # 3. Fallback to Spacy Named Entity Recognition (NER)
    doc = nlp(text)
    for ent in doc.ents:
        if ent.label_ == "PERSON":
            return ent.text

    return "Not Found"

def extract_qualifications(text):
    return list(set(QUALIFICATION_PATTERN.findall(text)))

def extract_skills(text):
    found_skills = set()
    for skill in SKILL_DICTIONARY:
        if re.search(rf'\b{re.escape(skill)}\b', text, re.IGNORECASE):
            found_skills.add(skill)
    return list(found_skills)

def extract_job_titles(text):
    return list(set(JOB_TITLE_PATTERN.findall(text)))

def extract_entities(file_path):
    # Switch from PyPDF2 to pdfplumber for better text extraction
    with pdfplumber.open(file_path) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)

    name = extract_name(text)

    phone = re.search(r'\b\d{10}\b', text)
    phone = phone.group() if phone else "Not Found"

    email = re.search(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', text)
    email = email.group() if email else "Not Found"

    experience = re.search(r'(\d+)\s+(years?|yrs?)\s+(of\s+)?experience', text, re.IGNORECASE)
    experience = int(experience.group(1)) if experience else 0

    qualifications = extract_qualifications(text)
    qualification = ", ".join(qualifications) if qualifications else "Not Found"

    skills = extract_skills(text)
    job_titles = extract_job_titles(text)
    skills += job_titles

    return {
        "name": name,
        "phone": phone,
        "email": email,
        "qualification": qualification,
        "skills": ",".join(skills),
        "experience": experience
    }

@app.post("/upload/")
async def upload_resumes(files: List[UploadFile] = File(...), db: Session = Depends(get_db)):
    for file in files:
        file_path = os.path.join(UPLOAD_DIR, file.filename)
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        extracted = extract_entities(file_path)
        resume = Resume(
            name=extracted["name"],
            phone=extracted["phone"],
            email=extracted["email"],
            qualification=extracted["qualification"],
            skills=extracted["skills"],
            experience=extracted["experience"],
            file_path=file_path
        )
        db.add(resume)

    db.commit()
    return {"message": "Resumes uploaded and processed successfully"}

@app.post("/rank/")
def rank_resumes(criteria: Criteria, db: Session = Depends(get_db)):
    candidates = db.query(Resume).all()

    def calculate_score(candidate):
        score = 0

        # Qualification Matching (Partial Match Supported)
        candidate_qualification = candidate.qualification.lower()
        criteria_qualification = criteria.qualification.lower()

        if candidate_qualification == criteria_qualification:
            score += 30
        elif criteria_qualification in candidate_qualification:
            score += 15
        else:
            score += 0

        # Skills Matching (Exact Match Only)
        candidate_skills = set(skill.strip().lower() for skill in candidate.skills.split(","))
        required_skills = set(skill.strip().lower() for skill in criteria.skills.split(","))
        exact_matches = candidate_skills & required_skills

        skill_score = (len(exact_matches) / max(len(required_skills), 1)) * 40
        score += skill_score

        # Experience Matching (Flexible - Partial Points if Near)
        experience_gap = abs(candidate.experience - criteria.experience)
        if experience_gap == 0:
            experience_score = 30
        elif experience_gap <= 5:
            experience_score = 30 * (1 - (experience_gap / 5))
        else:
            experience_score = 0

        score += experience_score

        return round(score, 2)

    for candidate in candidates:
        candidate.score = calculate_score(candidate)

    db.bulk_save_objects(candidates)
    db.commit()

    ranked = sorted(candidates, key=lambda x: x.score, reverse=True)
    return [
        {"id": c.id, "name": c.name, "phone": c.phone, "email": c.email, "score": c.score}
        for c in ranked[:criteria.resumes_selected]
    ]

@app.get("/resume/{resume_id}")
def get_resume(resume_id: int, db: Session = Depends(get_db)):
    resume = db.query(Resume).filter(Resume.id == resume_id).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found")
    return FileResponse(path=resume.file_path, filename=os.path.basename(resume.file_path))

@app.delete("/cleanup/")
def cleanup_resumes():
    for file_name in os.listdir(UPLOAD_DIR):
        file_path = os.path.join(UPLOAD_DIR, file_name)
        os.remove(file_path)
    return {"message": "All uploaded resumes have been cleaned up"}

@app.delete("/reset/")
def reset_database(db: Session = Depends(get_db)):
    try:
        for file_name in os.listdir(UPLOAD_DIR):
            os.remove(os.path.join(UPLOAD_DIR, file_name))

        db.query(Resume).delete()
        db.commit()
        return {"message": "Database and uploaded files have been reset successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error while resetting database: {e}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=5000, reload=True)