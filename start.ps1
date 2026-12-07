$ErrorActionPreference = "Stop"
$secureKey = Read-Host "Enter your OpenAI API key (input is hidden)" -AsSecureString
$keyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)

try {
    $env:OPENAI_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPointer)
    Remove-Item Env:SSLKEYLOGFILE -ErrorAction SilentlyContinue
    Set-Location $PSScriptRoot
    python .\server.py
}
finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPointer)
    $secureKey.Dispose()
    Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
}
