@echo off
setlocal
cd /d "%~dp0\.."

echo === [rag-guard-pg] Database Status and Counts ===
docker compose ps
echo.
docker compose exec -T postgres psql -U ragguard -d ragguard ^
  -c "SELECT namespace, COUNT(DISTINCT source_id) AS docs, COUNT(*) AS chunks FROM chunks GROUP BY namespace ORDER BY namespace;" ^
  -c "SELECT error_stage, COUNT(*) AS failed FROM ingestion_dlq GROUP BY error_stage ORDER BY failed DESC;" ^
  -c "SELECT run_tag, category, recall_at_k, faithfulness, refusal_acc FROM eval_runs ORDER BY created_at DESC LIMIT 8;"
pause
