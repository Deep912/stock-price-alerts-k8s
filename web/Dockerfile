FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/
RUN pip install -r requirements.txt --no-cache-dir
COPY app.py /app/
RUN useradd -m -u 1000 appuser
USER 1000
EXPOSE 8000
CMD [ "gunicorn", "--threads", "4", "-b", "0.0.0.0:8000", "app:app" ]