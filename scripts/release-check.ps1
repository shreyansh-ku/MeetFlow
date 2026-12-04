param(
    [string]$FrontendUrl = "http://localhost:5173",
    [string]$BackendUrl = "http://127.0.0.1:8000"
)

$ErrorActionPreference = "Stop"

$health = Invoke-RestMethod -Uri "$BackendUrl/health" -Method Get -TimeoutSec 30
if ($health.status -ne "ok") {
    throw "Backend health check failed."
}

$digest = Invoke-RestMethod -Uri "$BackendUrl/api/digests/weekly" -Method Get -TimeoutSec 30
$reminders = Invoke-RestMethod -Uri "$BackendUrl/api/reminders" -Method Get -TimeoutSec 30
$frontend = Invoke-RestMethod -Uri $FrontendUrl -Method Get -TimeoutSec 30
if (-not $frontend) {
    throw "Frontend health check failed."
}

[PSCustomObject]@{
    BackendHealth = "PASS"
    FrontendHttp = "PASS"
    WeeklyDigestApi = "PASS"
    RemindersApi = "PASS"
    DigestOwnerCount = $digest.owners.Count
    ReminderTimezone = $reminders.timezone
} | Format-List
