# Ticket 17: the app image for Azure Container Apps (Microsoft Learn: Azure Container Apps). One container: FastAPI + LangGraph + worker thread.
FROM python:3.10-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# ticket 20 dashboard: results come from these committed reports; nothing else from docs/ or evals/
COPY evals/__init__.py evals/compare.py ./evals/
COPY docs/eval/after_F6_real.json docs/eval/HELDOUT_after_F6_real.json docs/eval/with_judge_real_after_fixes.json      docs/eval/COST_baseline_real.json docs/eval/COST_optimized_real.json ./docs/eval/
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
