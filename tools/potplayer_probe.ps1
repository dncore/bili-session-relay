<#
    PotPlayer hidden-desktop probe.

    Starts a throw-away PotPlayer instance on a separate, invisible desktop,
    then samples its audio session, process I/O and window title until it
    either produces sustained audio or the time budget runs out. The visible
    desktop, keyboard focus and the user's own PotPlayer are never touched.

    Usage:
      powershell -NoProfile -ExecutionPolicy Bypass -File tools\potplayer_probe.ps1 -Url https://www.bilibili.com/video/BV...
    #>
param(
    [Parameter(Mandatory=$true)][string]$Url,
    [int]$Seconds = 45,
    [string]$Exe = 'C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe',
    [string]$Json,
    [ValidateSet('mute','volume','none')][string]$Silence = 'mute'
)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Threading;
using System.Runtime.InteropServices;
using System.Collections.Generic;

public static class ProbeNative {
  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class En {}
  [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IEn { int EnumAudioEndpoints(int flow, int mask, out IntPtr c); int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice d); }
  [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice { int Activate(ref Guid iid, uint ctx, IntPtr act, [MarshalAs(UnmanagedType.IUnknown)] out object o); int OpenPropertyStore(uint access, out IntPtr ps); int GetId(out IntPtr id); int GetState(out uint s); }
  [Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioEndpointVolume {
    int RegisterControlChangeNotify(IntPtr p); int UnregisterControlChangeNotify(IntPtr p);
    int GetChannelCount(out uint c); int SetMasterVolumeLevel(float l, ref Guid ctx); int SetMasterVolumeLevelScalar(float l, ref Guid ctx);
    int GetMasterVolumeLevel(out float l); int GetMasterVolumeLevelScalar(out float l);
    int SetChannelVolumeLevel(uint ch, float l, ref Guid ctx); int SetChannelVolumeLevelScalar(uint ch, float l, ref Guid ctx);
    int GetChannelVolumeLevel(uint ch, out float l); int GetChannelVolumeLevelScalar(uint ch, out float l);
    int SetMute(bool m, ref Guid ctx); int GetMute(out bool m);
  }
  [Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioSessionManager2 { int GetAudioSessionControl(IntPtr p, uint f, out IntPtr c); int GetSimpleAudioVolume(IntPtr p, uint f, out IntPtr c); int GetSessionEnumerator(out IAudioSessionEnumerator e); }
  [Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioSessionEnumerator { int GetCount(out int n); int GetSession(int i, out IAudioSessionControl2 s); }
  [Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioSessionControl2 { int GetState(out int s); int GetDisplayName(out IntPtr n); int SetDisplayName(IntPtr n, ref Guid ctx); int GetIconPath(out IntPtr n); int SetIconPath(IntPtr n, ref Guid ctx); int GetGroupingParam(out Guid g); int SetGroupingParam(ref Guid g, ref Guid ctx); int RegisterAudioSessionNotification(IntPtr n); int UnregisterAudioSessionNotification(IntPtr n); int GetSessionIdentifier(out IntPtr n); int GetSessionInstanceIdentifier(out IntPtr n); int GetProcessId(out uint pid); int IsSystemSoundsSession(); int SetDuckingPreference(bool opt); }
  [Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioMeterInformation { int GetPeakValue(out float p); }
  [Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface ISimpleAudioVolume { int SetMasterVolume(float v, ref Guid ctx); int GetMasterVolume(out float v); int SetMute(bool m, ref Guid ctx); int GetMute(out bool m); }

  public static bool EndpointMute(bool mute) {
    var en = (IEn)(new En()); IMMDevice d;
    if (en.GetDefaultAudioEndpoint(0, 0, out d) != 0) return false;
    Guid g = typeof(IAudioEndpointVolume).GUID; object o; d.Activate(ref g, 1, IntPtr.Zero, out o);
    var ev = (IAudioEndpointVolume)o; Guid c = Guid.Empty; ev.SetMute(mute, ref c); return true;
  }
  public static float EndpointVolume() {
    var en = (IEn)(new En()); IMMDevice d;
    if (en.GetDefaultAudioEndpoint(0, 0, out d) != 0) return -1;
    Guid g = typeof(IAudioEndpointVolume).GUID; object o; d.Activate(ref g, 1, IntPtr.Zero, out o);
    float v; ((IAudioEndpointVolume)o).GetMasterVolumeLevelScalar(out v); return v;
  }
  public static bool SetEndpointVolume(float v) {
    var en = (IEn)(new En()); IMMDevice d;
    if (en.GetDefaultAudioEndpoint(0, 0, out d) != 0) return false;
    Guid g = typeof(IAudioEndpointVolume).GUID; object o; d.Activate(ref g, 1, IntPtr.Zero, out o);
    Guid c = Guid.Empty; return ((IAudioEndpointVolume)o).SetMasterVolumeLevelScalar(v, ref c) == 0;
  }
  public static bool EndpointIsMuted() {
    var en = (IEn)(new En()); IMMDevice d;
    if (en.GetDefaultAudioEndpoint(0, 0, out d) != 0) return false;
    Guid g = typeof(IAudioEndpointVolume).GUID; object o; d.Activate(ref g, 1, IntPtr.Zero, out o);
    bool m; ((IAudioEndpointVolume)o).GetMute(out m); return m;
  }
  public static string Session(uint target) {
    var en = (IEn)(new En()); IMMDevice d;
    if (en.GetDefaultAudioEndpoint(0, 0, out d) != 0) return "no-default";
    Guid g = typeof(IAudioSessionManager2).GUID; object o; d.Activate(ref g, 1, IntPtr.Zero, out o);
    IAudioSessionEnumerator se; ((IAudioSessionManager2)o).GetSessionEnumerator(out se);
    int n; se.GetCount(out n);
    for (int i = 0; i < n; i++) {
      IAudioSessionControl2 sc; se.GetSession(i, out sc); uint pid; sc.GetProcessId(out pid);
      if (pid != target) continue;
      int st; sc.GetState(out st); float pk = 0;
      try { ((IAudioMeterInformation)sc).GetPeakValue(out pk); } catch {}
      bool muted = false; try { ((ISimpleAudioVolume)sc).GetMute(out muted); } catch {}
      return "state=" + st + " peak=" + pk.ToString("F3") + " muted=" + muted;
    }
    return "no-session";
  }

  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct SI { public int cb; public string r1, r2, r3; public int a, b, c, d, e, f, g, h; public short w1, w2; public IntPtr i1, i2, i3, i4; }
  [StructLayout(LayoutKind.Sequential)] struct PI { public IntPtr hp, ht; public int pid, tid; }
  public delegate bool EP(IntPtr h, IntPtr l);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateDesktop(string name, IntPtr a, IntPtr b, int c, uint d, IntPtr e);
  [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr OpenDesktop(string name, int f, bool inh, uint acc);
  [DllImport("user32.dll")] static extern bool EnumDesktopWindows(IntPtr d, EP cb, IntPtr l);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder sb, int n);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder sb, int n);
  [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool CreateProcess(string app, StringBuilder cmd, IntPtr a, IntPtr b, bool inh, uint flags, IntPtr env, string cwd, ref SI si, out PI pi);
  [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
  [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr h, uint code);

  public static int StartHidden(string exe, string args, out string deskName, out IntPtr proc) {
    deskName = "BiliProbe" + Guid.NewGuid().ToString("N").Substring(0, 8);
    IntPtr d = CreateDesktop(deskName, IntPtr.Zero, IntPtr.Zero, 0, 0x01FF, IntPtr.Zero);
    if (d == IntPtr.Zero) throw new Exception("CreateDesktop failed: " + Marshal.GetLastWin32Error());
    var si = new SI(); si.cb = Marshal.SizeOf(typeof(SI)); si.r2 = deskName; si.h = 1; si.w1 = 1; si.w2 = 1; PI pi;
    var cmd = new StringBuilder("\"" + exe + "\" " + args);
    if (!CreateProcess(null, cmd, IntPtr.Zero, IntPtr.Zero, false, 0x400, IntPtr.Zero, System.IO.Path.GetDirectoryName(exe), ref si, out pi))
      throw new Exception("CreateProcess failed: " + Marshal.GetLastWin32Error());
    proc = pi.hp; CloseHandle(pi.ht);
    return pi.pid;
  }
  public static string Title(string desk, int pid) {
    IntPtr d = OpenDesktop(desk, 0, false, 0x01FF); if (d == IntPtr.Zero) return "";
    var sb = new StringBuilder();
    EnumDesktopWindows(d, (h, l) => {
      uint p; GetWindowThreadProcessId(h, out p);
      if (p == (uint)pid) {
        var c = new StringBuilder(64); GetClassName(h, c, 64);
        if (c.ToString() == "PotPlayer64") { var t = new StringBuilder(300); GetWindowText(h, t, 300); sb.Append(t.ToString()); }
      }
      return true;
    }, IntPtr.Zero);
    CloseDesktop(d);
    return sb.ToString();
  }
  public static bool Kill(IntPtr proc) { bool ok = TerminateProcess(proc, 1); CloseHandle(proc); return ok; }
}
"@

if (-not (Test-Path -LiteralPath $Exe)) { throw "PotPlayer not found: $Exe" }
$exeDir = Split-Path -Leaf (Split-Path -Parent $Exe)
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Write-Output "# PotPlayer probe  $stamp"
Write-Output "# url=$Url"

$wasMuted = [ProbeNative]::EndpointIsMuted()
$wasVolume = [ProbeNative]::EndpointVolume()
if ($Silence -eq 'mute' -and -not $wasMuted) { [void][ProbeNative]::EndpointMute($true); Write-Output "# default output muted for the probe (restored afterwards)" }
if ($Silence -eq 'volume' -and $wasVolume -gt 0) { [void][ProbeNative]::SetEndpointVolume(0.0); Write-Output ("# default output volume set to 0 (was {0:P0}); restored afterwards" -f $wasVolume) }

$desk = ''; $proc = [IntPtr]::Zero
$pidn = [ProbeNative]::StartHidden($Exe, "/new `"$Url`"", [ref]$desk, [ref]$proc)
try {
  $t0 = Get-Date
  $samples = New-Object System.Collections.ArrayList
  $seenConn = @{}
  $lastTitle = ''; $lastSess = ''; $lastBeat = 0
  $tFirstTitle = $null; $tFirstApi = $null; $tFirstMedia = $null; $tAudio = $null; $tSustained = $null
  $audioRunStart = $null
  $deadline = $t0.AddSeconds($Seconds)

  while ((Get-Date) -lt $deadline) {
    $now = Get-Date
    $el = [Math]::Round(($now - $t0).TotalSeconds, 2)
    $p = Get-Process -Id $pidn -ErrorAction SilentlyContinue
    if (-not $p) { Write-Output ("t={0,5:N1}s  process exited" -f $el); break }
    $sess = [ProbeNative]::Session([uint32]$pidn)
    $title = [ProbeNative]::Title($desk, $pidn)
    if ($title -and $null -eq $tFirstTitle) { $tFirstTitle = $el }
    if ($sess -match 'state=1' -and $null -eq $tAudio) { $tAudio = $el }
    if ($sess -match 'state=1') { if ($null -eq $audioRunStart) { $audioRunStart = $el } elseif ($null -eq $tSustained -and ($el - $audioRunStart) -ge 2.0) { $tSustained = $audioRunStart } } else { $audioRunStart = $null }

    $cpu = [Math]::Round($p.TotalProcessorTime.TotalSeconds, 2)
    $ws = [Math]::Round($p.WorkingSet64 / 1MB)
    $io = 0
    try { $io = [Math]::Round((Get-CimInstance Win32_Process -Filter "ProcessId=$pidn").ReadTransferCount / 1MB, 1) } catch {}

    $newConns = @()
    if (($samples.Count % 2) -eq 0) {
      try {
        foreach ($c in (Get-NetTCPConnection -OwningProcess $pidn -ErrorAction SilentlyContinue)) {
          if ($c.State -in 'Listen','Bound','TimeWait','CloseWait','Closed') { continue }
          $key = "$($c.RemoteAddress):$($c.RemotePort):$($c.State)"
          if (-not $seenConn.ContainsKey($key)) {
            $seenConn[$key] = $el
            $newConns += $key
            $isApi = $c.RemotePort -eq 443 -or $c.RemotePort -eq 80
            $isMedia = ($c.RemotePort -ne 443 -and $c.RemotePort -ne 80)
            if ($isApi -and $null -eq $tFirstApi) { $tFirstApi = $el }
            if ($isMedia -and $null -eq $tFirstMedia) { $tFirstMedia = $el }
          }
        }
      } catch {}
    }

    $changed = ($title -ne $lastTitle) -or ($sess -ne $lastSess) -or ($newConns.Count -gt 0)
    $row = [ordered]@{ t = $el; cpu = $cpu; ws_mb = $ws; io_mb = $io; session = $sess; title = $title; new_conns = ($newConns -join ',') }
    [void]$samples.Add($row)
    $beat = (($el - $lastBeat) -ge 4)
    if ($changed -or $beat) { $lastBeat = $el
      Write-Output ("t={0,5:N1}s  {1,-34}  cpu={2,6}  io={3,6}MB  {4}{5}" -f $el, $sess, $cpu, $io, ($title -replace ' - PotPlayer$', ''), $(if ($newConns.Count) { '  +' + ($newConns -join ',') } else { '' }))
      $lastTitle = $title; $lastSess = $sess
    }
    if ($null -ne $tSustained -and $el -gt ($tSustained + 6)) { break }
    Start-Sleep -Milliseconds 500
  }

  Write-Output ""
  Write-Output ("summary: title@{0}s api@{1}s media@{2}s audio@{3}s sustained@{4}s samples={5}" -f $tFirstTitle, $tFirstApi, $tFirstMedia, $tAudio, $tSustained, $samples.Count)
  if ($Json) {
    $out = [ordered]@{ url = $Url; started = $stamp; first_title = $tFirstTitle; first_api_conn = $tFirstApi; first_media_conn = $tFirstMedia; first_audio = $tAudio; sustained_audio = $tSustained; samples = $samples }
    ($out | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath $Json -Encoding UTF8
    Write-Output "json: $Json"
  }
}
finally {
  try { if ($proc -ne [IntPtr]::Zero) { [void][ProbeNative]::Kill($proc) } } catch {}
  Start-Sleep -Milliseconds 300
  if ($Silence -eq 'mute' -and -not $wasMuted) { [void][ProbeNative]::EndpointMute($false) }
  if ($Silence -eq 'volume' -and $wasVolume -gt 0) { [void][ProbeNative]::SetEndpointVolume($wasVolume) }
  Write-Output "# hidden instance stopped; output state restored"
}



