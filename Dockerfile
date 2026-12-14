FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r requirements.txt && python -m pip check
COPY models/ models/
COPY catalog/rooms.txt catalog/subjects.txt catalog/
COPY bot.py catalog.py glyphs.py local.py paddle.py scan.py timetable.py widget.py Schedule.js ./
USER 1000:1000
CMD ["python", "bot.py"]
