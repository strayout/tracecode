param(
    [Parameter(Mandatory=$true)][string]$PptxPath,
    [Parameter(Mandatory=$true)][string]$OutPngDir,
    [Parameter(Mandatory=$false)][string]$OutPdfPath = ""
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $OutPngDir | Out-Null

$ppt = New-Object -ComObject PowerPoint.Application
$pres = $null
try {
    $pres = $ppt.Presentations.Open($PptxPath, $true, $false, $false)
    # Export every slide as 1920x1080 PNG
    $idx = 1
    foreach ($slide in $pres.Slides) {
        $pngPath = Join-Path $OutPngDir ("Slide{0:D2}.png" -f $idx)
        $slide.Export($pngPath, "PNG", 1920, 1080)
        $idx++
    }
    if ($OutPdfPath -ne "") {
        $pres.SaveAs($OutPdfPath, 32) # ppSaveAsPDF = 32
    }
    Write-Output ("EXPORTED_SLIDES=" + ($idx - 1))
}
finally {
    if ($pres -ne $null) { $pres.Close() }
    $ppt.Quit()
    [System.Runtime.Interopservices.Marshal]::ReleaseComObject($ppt) | Out-Null
}
