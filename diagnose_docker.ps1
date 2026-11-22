Write-Host "=== Open Solar Platform Network Diagnostics ===" -ForegroundColor Cyan

$pgNet = docker inspect solar-postgres --format '{{range $k, $v := .NetworkSettings.Networks}}Network: [{{$k}}] | IP: {{$v.IPAddress}}{{end}}' 2>$null
$gfNet = docker inspect solar-grafana --format '{{range $k, $v := .NetworkSettings.Networks}}Network: [{{$k}}] | IP: {{$v.IPAddress}}{{end}}' 2>$null

Write-Host "solar-postgres: $pgNet" -ForegroundColor Green
Write-Host "solar-grafana:  $gfNet" -ForegroundColor Yellow
Write-Host "===============================================" -ForegroundColor Cyan
