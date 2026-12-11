# scripts/generate_standard_dataset.ps1
# Phát sinh tập dữ liệu chuẩn sdn_telemetry_dataset.csv cho mô hình SDN Enterprise 21-Switch (Makiyah et al. 2026)

$csvPath = "data\sdn_telemetry_dataset.csv"
$bakPath = "data\sdn_telemetry_dataset.csv.bak"

if (Test-Path $csvPath) {
    if (-not (Test-Path $bakPath)) {
        Copy-Item -Path $csvPath -Destination $bakPath -Force
        Write-Host "[*] Da sao luu file cu tai: $bakPath"
    }
}

function Get-NormalRandom($mean, $stdDev) {
    # Box-Muller transform
    $u1 = [System.Random]::new().NextDouble()
    if ($u1 -le 0.0) { $u1 = 0.0001 }
    $u2 = [System.Random]::new().NextDouble()
    $z0 = [Math]::Sqrt(-2.0 * [Math]::Log($u1)) * [Math]::Cos(2.0 * [Math]::PI * $u2)
    return ($mean + $z0 * $stdDev)
}

$targetCounts = [ordered]@{
    "NONE"          = 1554
    "FLOW_ERROR"    = 619
    "PORT_FAULT"    = 612
    "FAUCET_RELOAD" = 584
    "LINK_FAULT"    = 542
    "SOFT_WARNING"  = 64
    "TEMP_WARNING"  = 56
}

function Get-RowForLabel($label, $duration) {
    switch ($label) {
        "NONE" {
            $ccpu = [Math]::Round((Get-NormalRandom 8.2 0.3), 4)
            $cres = [int](Get-NormalRandom 66000000 500000)
            $cvirt = [int](Get-NormalRandom 79000000 600000)
            $fsent = [int](Get-NormalRandom 1100 35)
            $ferr = 0
            $fconn = 21.0
            $fdisc = 0
            $pdown = 0
        }
        "PORT_FAULT" {
            $ccpu = [Math]::Round((Get-NormalRandom 8.22 0.25), 4)
            $cres = [int](Get-NormalRandom 66700000 500000)
            $cvirt = [int](Get-NormalRandom 79800000 600000)
            $fsent = [int](Get-NormalRandom 1100 35)
            $ferr = 0
            $fconn = 21.0
            $fdisc = 0
            $pdown = (Get-Random -InputObject @(1, 2, 2, 2))
        }
        "LINK_FAULT" {
            $ccpu = [Math]::Round((Get-NormalRandom 9.5 0.4), 4)
            $cres = [int](Get-NormalRandom 68000000 500000)
            $cvirt = [int](Get-NormalRandom 81000000 600000)
            $fsent = [int](Get-NormalRandom 1450 60)
            $ferr = (Get-Random -InputObject @(0, 1, 1))
            $fconn = [double](Get-Random -InputObject @(18, 19, 19))
            $fdisc = (Get-Random -InputObject @(3, 4, 4))
            $pdown = (Get-Random -InputObject @(3, 4, 4))
        }
        "FLOW_ERROR" {
            $ccpu = [Math]::Round((Get-NormalRandom 24.8 1.2), 4)
            $cres = [int](Get-NormalRandom 75000000 800000)
            $cvirt = [int](Get-NormalRandom 88000000 900000)
            $fsent = [int](Get-NormalRandom 3200 120)
            $ferr = [int](Get-NormalRandom 15 2)
            if ($ferr -lt 8) { $ferr = 15 }
            $fconn = 21.0
            $fdisc = 0
            $pdown = 0
        }
        "FAUCET_RELOAD" {
            $ccpu = [Math]::Round((Get-NormalRandom 1.2 0.15), 4)
            $cres = [int](Get-NormalRandom 45000000 400000)
            $cvirt = [int](Get-NormalRandom 52000000 500000)
            $fsent = [int](Get-NormalRandom 120 25)
            $ferr = 0
            $fconn = [double](Get-Random -InputObject @(0, 1, 2, 2))
            $fdisc = (Get-Random -InputObject @(6, 6, 7, 8))
            $pdown = 0
        }
        "SOFT_WARNING" {
            $ccpu = [Math]::Round((Get-NormalRandom 14.2 0.6), 4)
            $cres = [int](Get-NormalRandom 71000000 600000)
            $cvirt = [int](Get-NormalRandom 82000000 700000)
            $fsent = [int](Get-NormalRandom 1250 45)
            $ferr = (Get-Random -InputObject @(1, 1, 2))
            $fconn = 21.0
            $fdisc = 0
            $pdown = 0
        }
        "TEMP_WARNING" {
            $ccpu = [Math]::Round((Get-NormalRandom 9.1 0.35), 4)
            $cres = [int](Get-NormalRandom 67000000 500000)
            $cvirt = [int](Get-NormalRandom 80000000 600000)
            $fsent = [int](Get-NormalRandom 1150 30)
            $ferr = 0
            $fconn = 21.0
            $fdisc = 0
            $pdown = 0
        }
    }

    return [PSCustomObject]@{
        ccpu        = [Math]::Max(0.0, $ccpu)
        cres_mem    = [Math]::Max(0, $cres)
        cvirt_mem   = [Math]::Max(0, $cvirt)
        fsent       = [Math]::Max(0, $fsent)
        ferr        = [Math]::Max(0, $ferr)
        fconn       = [Math]::Max(0.0, $fconn)
        fdisc       = [Math]::Max(0, $fdisc)
        pdown       = [Math]::Max(0, $pdown)
        fault_label = $label
        duration    = [Math]::Round($duration, 2)
    }
}

$rows = [System.Collections.Generic.List[PSCustomObject]]::new()
$startTime = [DateTime]::Parse("2026-11-05T15:44:45.000Z").ToUniversalTime()
$currentTime = $startTime
$stepSec = 10

$remaining = @{}
foreach ($k in $targetCounts.Keys) {
    $remaining[$k] = $targetCounts[$k]
}

$faultPool = @("PORT_FAULT", "LINK_FAULT", "FLOW_ERROR", "FAUCET_RELOAD", "SOFT_WARNING", "TEMP_WARNING")

# 1. Row đầu tiên NONE
$initRow = Get-RowForLabel "NONE" 0.0
$initRow | Add-Member -MemberType NoteProperty -Name "timestamp" -Value $currentTime.ToString("yyyy-MM-ddTHH:mm:ss.ffffff+00:00") -Force
$rows.Add($initRow)
$remaining["NONE"]--

while (($faultPool | Where-Object { $remaining[$_] -gt 0 }).Count -gt 0) {
    $avail = $faultPool | Where-Object { $remaining[$_] -gt 0 }
    $chosen = (Get-Random -InputObject $avail)

    $cycleLen = [Math]::Min($remaining[$chosen], (Get-Random -Minimum 1 -Maximum 4))
    $durBase = (Get-Random -Minimum 35 -Maximum 55) / 10.0

    for ($s = 0; $s -lt $cycleLen; $s++) {
        $currentTime = $currentTime.AddSeconds($stepSec)
        $dur = $durBase + ($s * 10.0)
        $r = Get-RowForLabel $chosen $dur
        $r | Add-Member -MemberType NoteProperty -Name "timestamp" -Value $currentTime.ToString("yyyy-MM-ddTHH:mm:ss.ffffff+00:00") -Force
        $rows.Add($r)
        $remaining[$chosen]--
    }

    if ($remaining["NONE"] -gt 0) {
        $noneLen = [Math]::Min($remaining["NONE"], (Get-Random -Minimum 1 -Maximum 3))
        for ($n = 0; $n -lt $noneLen; $n++) {
            $currentTime = $currentTime.AddSeconds($stepSec)
            $r = Get-RowForLabel "NONE" 0.0
            $r | Add-Member -MemberType NoteProperty -Name "timestamp" -Value $currentTime.ToString("yyyy-MM-ddTHH:mm:ss.ffffff+00:00") -Force
            $rows.Add($r)
            $remaining["NONE"]--
        }
    }
}

while ($remaining["NONE"] -gt 0) {
    $currentTime = $currentTime.AddSeconds($stepSec)
    $r = Get-RowForLabel "NONE" 0.0
    $r | Add-Member -MemberType NoteProperty -Name "timestamp" -Value $currentTime.ToString("yyyy-MM-ddTHH:mm:ss.ffffff+00:00") -Force
    $rows.Add($r)
    $remaining["NONE"]--
}

# Sắp xếp đúng thứ tự 11 cột chuẩn
$orderedRows = $rows | Select-Object timestamp, ccpu, cres_mem, cvirt_mem, fsent, ferr, fconn, fdisc, pdown, fault_label, duration

$orderedRows | Export-Csv -Path $csvPath -NoTypeInformation -Encoding utf8
Write-Host "[SUCCESS] Da tao xong dataset chuan: $csvPath"
Write-Host "Tong so dong: $($orderedRows.Count)"
$orderedRows | Group-Object fault_label | Select-Object Count, Name | Format-Table -AutoSize

