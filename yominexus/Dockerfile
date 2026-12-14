FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir --only-binary=:all: Pillow==13.0.0
COPY i18n.py ./
COPY locales ./locales
RUN mkdir /data && chown 65532:65532 /data
COPY artwork.py work_identity.py volume_synopsis.py publisher_summary.py tome_description.py wikipedia_contents.py assembly_settings.py chapter_retirement.py series-progress.js volume_automation.py series_ui.py app.py admin_ui.py admin_auth.py volume_workflow.py library_status.py publication_status.py tome_jobs.py volume_builder.py requests_manager.py direct_reader.py direct-reader.js direct-reader.css bridge.js style.css ./
USER 65532:65532
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD python -c "import json,os,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/health',timeout=3))['service']=='yominexus'"
CMD ["python", "-B", "-u", "app.py"]
