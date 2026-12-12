FROM python:3.11-slim-bookworm
WORKDIR /srv/bid
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY mvp mvp
COPY ["templates/나라장터_맞춤공고_양식.docx", "templates/"]
COPY scripts scripts
COPY migrations migrations
COPY tests tests
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "mvp.app:app", "--host", "0.0.0.0", "--port", "8000"]
