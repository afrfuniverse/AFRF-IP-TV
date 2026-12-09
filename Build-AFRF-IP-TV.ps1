$ErrorActionPreference='Stop'
$root = $PSScriptRoot
$sdk = $env:ANDROID_HOME
if (!$sdk) { $sdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if (!$env:JAVA_HOME) { throw 'Set JAVA_HOME to the JDK directory before building.' }
$bin=Join-Path $env:JAVA_HOME 'bin'
$tools=Join-Path $sdk 'build-tools\36.0.0'
$jar=Join-Path $sdk 'platforms\android-36\android.jar'
$intermediate=Join-Path $root 'build'
$generated=Join-Path $intermediate 'generated'
$classes=Join-Path $intermediate 'classes'
$dex=Join-Path $intermediate 'dex'
foreach($folder in @($generated,$classes,$dex)){New-Item -ItemType Directory -Force -Path $folder | Out-Null}
function Invoke-Required($binary,[string[]]$arguments) {
    & $binary @arguments
    if($LASTEXITCODE -ne 0){throw "$([System.IO.Path]::GetFileName($binary)) failed with exit code $LASTEXITCODE"}
}
Invoke-Required "$tools\aapt2.exe" @('compile','--dir',"$root\res",'-o',"$intermediate\res.zip")
Invoke-Required "$tools\aapt2.exe" @('link','-o',"$intermediate\resources.apk",'-I',$jar,'--manifest',"$root\AndroidManifest.xml",'--java',$generated,"$intermediate\res.zip")
$sources=@(Get-ChildItem -Path "$root\src",$generated -Filter '*.java' -File -Recurse | ForEach-Object FullName)
Invoke-Required "$bin\javac.exe" (@('-encoding','UTF-8','-proc:none','--release','8','-classpath',$jar,'-d',$classes)+$sources)
Invoke-Required "$bin\jar.exe" @('--create','--file',"$intermediate\classes.jar",'-C',$classes,'.')
Invoke-Required "$tools\d8.bat" @('--release','--min-api','23','--lib',$jar,'--output',$dex,"$intermediate\classes.jar")
Invoke-Required 'python' @("$root\assemble.py")
Invoke-Required "$tools\zipalign.exe" @('-f','-p','4',"$intermediate\unsigned.apk","$intermediate\aligned.apk")
$secure = $env:AFRF_ANDROID_SIGNING_DIR
if (!$secure) { $secure = Join-Path $root 'signing-private' }
New-Item -ItemType Directory -Force -Path $secure | Out-Null
$sid=[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls.exe $secure /inheritance:r /grant:r "*$($sid):(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' | Out-Null
if($LASTEXITCODE -ne 0){throw 'Signing key directory could not be protected'}
$secret=Join-Path $secure 'keypass.txt'
$key=Join-Path $secure 'crow-tower-tv.p12'
if(!(Test-Path -LiteralPath $secret) -and !(Test-Path -LiteralPath $key)){
    [IO.File]::WriteAllText($secret,[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
}
if(!(Test-Path -LiteralPath $secret)){throw 'Signing password missing'}
$env:CROW_ANDROID_KEYPASS=[IO.File]::ReadAllText($secret)
try {
    if(!(Test-Path -LiteralPath $key)){
        Invoke-Required "$bin\keytool.exe" @('-genkeypair','-noprompt','-keystore',$key,'-storetype','PKCS12','-storepass:env','CROW_ANDROID_KEYPASS','-alias','crow-tower-tv','-keyalg','RSA','-keysize','3072','-validity','10000','-dname','CN=AFRF IP TV')
    }
    Invoke-Required "$tools\apksigner.bat" @('sign','--ks',$key,'--ks-key-alias','crow-tower-tv','--ks-pass','env:CROW_ANDROID_KEYPASS','--v4-signing-enabled','false','--out',"$intermediate\AFRF-IP-TV-1.0.1.apk","$intermediate\aligned.apk")
} finally {
    Remove-Item Env:CROW_ANDROID_KEYPASS -ErrorAction SilentlyContinue
}
$apk="$intermediate\AFRF-IP-TV-1.0.1.apk"
Invoke-Required "$tools\apksigner.bat" @('verify','--verbose','--print-certs',$apk)
Invoke-Required "$tools\zipalign.exe" @('-c','-p','4',$apk)
Invoke-Required "$tools\aapt2.exe" @('dump','badging',$apk)
