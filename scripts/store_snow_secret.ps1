# Stores the ServiceNow OAuth client (client credentials grant) in AWS Secrets Manager secret cloudops/servicenow.
# The secret is typed/pasted at a hidden prompt and written via a temp file that is deleted immediately.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\store_snow_secret.ps1 [-Profile name] [-Region region]
param(
    [string]$Profile = "cloudops-agentic-ai-admin",
    [string]$Region = "ap-south-1"
)

$cid = (Read-Host "Paste the Client ID").Trim()
if ($cid -notmatch '^[A-Za-z0-9]{20,64}$') {
    Write-Host "That does not look like a ServiceNow Client ID (expected 32 letters/digits). Nothing was stored." -ForegroundColor Red
    exit 1
}
$sec = Read-Host "Paste the Client secret (hidden)" -AsSecureString
$plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
if ([string]::IsNullOrWhiteSpace($plain)) {
    Write-Host "Empty secret. Nothing was stored." -ForegroundColor Red
    exit 1
}

$tmp = New-TemporaryFile
try {
    @{ client_id = $cid; client_secret = $plain.Trim() } | ConvertTo-Json -Compress |
        Set-Content -Path $tmp -Encoding ascii -NoNewline
    aws secretsmanager put-secret-value --secret-id cloudops/servicenow --secret-string "file://$tmp" `
        --region $Region --profile $Profile --query "{Name:Name,VersionId:VersionId}" --output table
    if ($LASTEXITCODE -eq 0) { Write-Host "Stored." -ForegroundColor Green }
}
finally {
    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    $plain = $null
}
