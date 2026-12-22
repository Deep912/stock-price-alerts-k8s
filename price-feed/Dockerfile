FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/
RUN pip install -r requirements.txt --no-cache-dir
COPY price_feed.py /app/
RUN useradd -m -u 1000 appuser
USER 1000
CMD [ "python", "price_feed.py" ]