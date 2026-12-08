param([switch]$Install, [Parameter(Mandatory=$true)][string[]]$Program)
$ErrorActionPreference = 'Stop'
$destinations = @('0.0.0.0-126.255.255.255','128.0.0.0-255.255.255.255','::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff')
$hash = [Security.Cryptography.SHA256]::Create()
foreach ($item in $Program) {
    $path = [IO.Path]::GetFullPath($item)
    if ($path -notmatch '\\magpie(?:-windows-amd64)?\.(exe|com)$') { throw 'Expected a Magpie executable' }
    $digest = $hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($path.ToLowerInvariant()))
    $id = 'PersonalWorkbench-Magpie-Offline-' + [BitConverter]::ToString($digest,0,8).Replace('-','')
    if ($Install) {
        $params = @{Name=$id; Description='Block non-loopback destinations for this Magpie program';
                    Enabled='True'; Profile='Any'; Direction='Outbound'; Action='Block'; Program=$path;
                    RemoteAddress=$destinations; Protocol='Any'; PolicyStore='PersistentStore'}
        if (Get-NetFirewallRule -Name $id -PolicyStore PersistentStore -ErrorAction SilentlyContinue) {
            Set-NetFirewallRule @params | Out-Null
        } else {
            New-NetFirewallRule @params -DisplayName "Magpie local only ($([IO.Path]::GetFileName($path)))" | Out-Null
        }
    }
    $rule = Get-NetFirewallRule -Name $id -PolicyStore ActiveStore
    $app = $rule | Get-NetFirewallApplicationFilter
    $network = $rule | Get-NetFirewallAddressFilter
    if ($rule.Direction -ne 'Outbound' -or $rule.Action -ne 'Block' -or $rule.Enabled -ne 'True' -or
        $rule.Profile -ne 'Any' -or [Environment]::ExpandEnvironmentVariables($app.Program) -ne $path -or
        (Compare-Object ($destinations | Sort-Object) ($network.RemoteAddress | Sort-Object))) {
        throw "Offline rule verification failed for $path"
    }
}
if (@(Get-NetFirewallProfile -PolicyStore ActiveStore | Where-Object {
    $_.Enabled -ne 'True' -or $_.AllowLocalFirewallRules -eq 'False'
}).Count) { throw 'A firewall profile does not enforce local rules' }
'Magpie offline firewall verified'
