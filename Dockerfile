# M0 stub. M9 replaces this with the image that serves the front door.
FROM python:3.12-slim
LABEL org.harness.stage="m0"
WORKDIR /app
ENV PORT=8080
EXPOSE 8080
CMD ["python", "-c", "print('dockerfile stub; completed in M9')"]
