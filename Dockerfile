FROM docker.io/library/python:3.15-slim

# icloudpd's wheel ships its own binary. Dependabot keeps the pin current,
# because icloudpd follows Apple's changes to the sign-in.
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY icloud_signin /app/icloud_signin
WORKDIR /app
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
ENTRYPOINT ["python", "-m", "icloud_signin"]
CMD ["serve"]
