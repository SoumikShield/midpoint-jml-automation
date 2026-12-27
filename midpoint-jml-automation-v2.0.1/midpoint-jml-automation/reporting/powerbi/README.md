# Power BI report

Put the dashboard here (`globaltech-iam.pbix`) and export a PDF and page screenshots to `docs/img/`.

* Build it on `../sample/` (simulated, committed) or on a live export in `../out/` (`make export`).
* The data model, relationships, DAX measures and the seven pages are described in
  [docs/reporting.md](../../docs/reporting.md).
* Keep the data source a **relative folder path** parameter so the report refreshes from either folder.
