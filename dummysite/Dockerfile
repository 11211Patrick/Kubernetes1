FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .

# Run as a normal user: the controller does not need root inside the container
RUN useradd --create-home controller
USER controller

ENV PYTHONUNBUFFERED=1

CMD ["python", "main.py"]