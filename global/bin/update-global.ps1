#Requires -Version 7.4
<#
.SYNOPSIS
    Updates the global agent-standards install in a home directory from the committed state of the repository.
.DESCRIPTION
    The install lives in ~/.config/agents. The hook scripts, the plugin, the reply rules and this updater are refreshed in full. Only
    the skills and subagents already installed are refreshed, and none is ever added. A file is removed only when the
    previously installed commit shipped it and the new one no longer does. Afterwards the skill links in
    ~/.config/codex/skills of that home are brought in step. From the one source of the reply rules it generates the
    reply rules block in ~/.config/agents/AGENTS.md, the claude.ai profile text beside the rules, and, only with
    -OutputStyle, on a yes, or when the file is there already, the Claude Code output style. The first time it adds
    the block it saves AGENTS.md as AGENTS.md.bak-<time>, and it takes out the old writing sections only after a yes.
    When AGENTS_BACKUP_DIR is set, or a folder is given at the prompt, it first copies the two things it writes outside
    the upstream copies, ~/.config/agents/AGENTS.md and ~/.claude/output-styles, there. A file removed upstream that a
    hook wiring still names is kept, listed in ~/.config/agents/.upstream-kept, and removed by the first later run that
    finds it no longer wired. Nothing else under ~/.claude is written: Claude Code takes its skills, subagents and hooks as
    plugins, and an install made before them is only named, with a pointer to its migration. Exits 1 when no install
    is found, the install predates ~/.config/agents, a git step fails, or the backup could not be written, 2 when a
    required command is missing.
.PARAMETER DryRun
    List what would change and write nothing.
.PARAMETER OutputStyle
    Write ~/.claude/output-styles/reply-rules.md without asking.
.PARAMETER Source
    A local clone, read at its HEAD commit, or a URL to clone.
.PARAMETER HomeDir
    The home directory that holds the install.
.EXAMPLE
    pwsh -NoProfile -File ~/.config/agents/bin/update-global.ps1 -DryRun
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$OutputStyle,
    [ValidateNotNullOrEmpty()][string]$Source = 'https://github.com/Lukk17/agent-standards.git',
    [ValidateNotNullOrEmpty()][string]$HomeDir = $HOME
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$UpstreamPaths = @('.agents/hooks', '.agents/plugin', '.agents/instructions', 'global/bin', '.agents/skills', '.agents/agents', '.codex/agents', '.github/agents')
$WiringFiles = @('.codex/config.toml', '.github/hooks/preflight.json', 'docs/GLOBAL_SETUP.md')
$InstallDir = '.config/agents'
$CodexHomeDir = '.config/codex'
$LegacyInstallDir = '.agents'
$SubagentTrees = @(
    @('.config/agents/agents', '.agents/agents'),
    @("$CodexHomeDir/agents", '.codex/agents'),
    @('.config/copilot/agents', '.github/agents')
)
$ReservedSkillNames = @('synced', '.trash')
# Skills upstream renamed, old name to new. An installed old one moves to the new name.
$RenamedSkills = @{ 'security-review' = 'application-security-review' }
# The live hook wiring of each agent in the home directory. A hook file one of
# them still names is never pruned, because the agent would lose that hook.
$LiveWiringFiles = @('.claude/settings.json', "$CodexHomeDir/hooks.json", "$CodexHomeDir/config.toml")
$LiveWiringDirs = @('.config/copilot/hooks', '.copilot/hooks')
$script:StillWired = [Collections.Generic.List[string]]::new()
$SkillLinkHook = 'hooks/claude/sync-skill-links/sync_skill_links.py'
# The home-relative files kept because a wiring still named them, one per line,
# so a later run removes each once nothing names it, whatever commit it records.
$KeptFile = "$InstallDir/.upstream-kept"
$script:KeptNext = [Collections.Generic.List[string]]::new()
# Folders of the hooks directory the OpenCode and Kilo Code plugin never runs a script from.
$RunnerSkippedFolders = @('claude', 'copilot')
# Scripts that plugin never starts as a hook, because a hook imports them.
$RunnerImportedScripts = @('gate_rules.py')
$WiringAdvice = 'Take it in with the one-line command that writes the hook file of Codex or Copilot, under "Per-agent setup" in docs/GLOBAL_SETUP.md, run against a new temporary copy.'
$ClaudeHomeDir = '.claude'
$ClaudeHookMarker = '.config/agents/hooks/'
$ReplyRulesSource = '.agents/instructions/reply-rules.md'
$AgentsFile = "$InstallDir/AGENTS.md"
$ProfileFile = "$InstallDir/instructions/claude-ai-profile.md"
$OutputStyleFile = "$ClaudeHomeDir/output-styles/reply-rules.md"
$RulesBegin = '<!-- BEGIN agent-standards reply rules, generated from .agents/instructions/reply-rules.md, edit that file and run the updater -->'
$RulesEnd = '<!-- END agent-standards reply rules -->'
# The sections of the reply rules the claude.ai profile leaves out.
$ProfileLeftOut = @('When to write', 'Status block')
# The sections of ~/.config/agents/AGENTS.md the reply rules block replaces.
$OldWritingSections = @('No AI tells', 'Plain, common words')
$BackupVariable = 'AGENTS_BACKUP_DIR'
# The files and folders under the home directory the backup copies: what this updater writes that is not an upstream copy.
$BackupItems = @($AgentsFile, "$ClaudeHomeDir/output-styles")
$BackupEnvFile = '.config/environment.d/61-agents-backup.conf'

$Counts = @{ update = 0; add = 0; remove = 0; unchanged = 0; keep = 0; skip = 0 }

function Exit-WithError([string]$Message, [int]$Code = 1) {
    [Console]::Error.WriteLine("update-global: $Message")
    exit $Code
}

function Test-GitCommand([string[]]$GitArgument) {
    $PSNativeCommandUseErrorActionPreference = $false
    & git @GitArgument 2>$null | Out-Null
    return $LASTEXITCODE -eq 0
}

function Get-GitOutput([string[]]$GitArgument) {
    $PSNativeCommandUseErrorActionPreference = $false
    $lines = @(& git @GitArgument 2>$null)
    if ($LASTEXITCODE -ne 0) {
        return $null
    }
    return , [string[]]$lines
}

function Get-OrdinalSorted([string[]]$Value) {
    $sorted = [string[]]@($Value)
    [Array]::Sort($sorted, [StringComparer]::Ordinal)
    return , $sorted
}

function Join-Relative([string]$Root, [string]$Relative) {
    return [IO.Path]::Combine($Root, $Relative.Replace('/', [IO.Path]::DirectorySeparatorChar))
}

function Get-RelativeFileList([string]$Root) {
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
        return , [string[]]@()
    }
    $files = @(Get-ChildItem -LiteralPath $Root -Recurse -File -Force | ForEach-Object {
            [IO.Path]::GetRelativePath($Root, $_.FullName).Replace([IO.Path]::DirectorySeparatorChar, '/')
        })
    return Get-OrdinalSorted -Value $files
}

function Get-VisibleNameList([string]$Root, [switch]$Directory) {
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
        return , [string[]]@()
    }
    $items = if ($Directory) { Get-ChildItem -LiteralPath $Root -Directory -Force } else { Get-ChildItem -LiteralPath $Root -File -Force }
    $names = @($items | Where-Object { -not $_.Name.StartsWith('.') } | ForEach-Object Name)
    return Get-OrdinalSorted -Value $names
}

function Write-Action([string]$Verb, [string]$Relative, [string]$Note = '') {
    $Counts[$Verb]++
    '{0,-7} ~/{1}{2}' -f $Verb, $Relative, $Note
}

function Copy-UpstreamFile([string]$UpstreamFile, [string]$Relative) {
    $target = Join-Relative $HomeDir $Relative

    if (Test-Path -LiteralPath $target -PathType Leaf) {
        if ((Get-FileHash -LiteralPath $UpstreamFile).Hash -eq (Get-FileHash -LiteralPath $target).Hash) {
            $Counts.unchanged++
            return
        }
        Write-Action -Verb 'update' -Relative $Relative
    }
    elseif (Test-Path -LiteralPath $target) {
        Write-Action -Verb 'skip' -Relative $Relative -Note ' (not a regular file, left alone)'
        return
    }
    else {
        Write-Action -Verb 'add' -Relative $Relative
    }

    if (-not $DryRun) {
        New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($target)) | Out-Null
        Copy-Item -LiteralPath $UpstreamFile -Destination $target -Force
    }
}

function Remove-InstalledFile {
    [CmdletBinding(SupportsShouldProcess)]
    param([string]$Target, [string]$Root)

    if (-not $PSCmdlet.ShouldProcess($Target, 'Remove')) {
        return
    }
    Remove-Item -LiteralPath $Target -Force
    Remove-EmptyFolders -Directory ([IO.Path]::GetDirectoryName($Target)) -StopAt $Root
}

# Removes Directory and then each parent while it is empty, hidden ones included, up to StopAt, which stays.
function Remove-EmptyFolders([string]$Directory, [string]$StopAt) {
    while ($Directory -ne $StopAt -and (Test-Path -LiteralPath $Directory -PathType Container) -and
        -not (Get-ChildItem -LiteralPath $Directory -Force | Select-Object -First 1)) {
        Remove-Item -LiteralPath $Directory -Force
        $Directory = [IO.Path]::GetDirectoryName($Directory)
    }
}

# True when a live wiring file names the home-relative path, with forward
# slashes, with backslashes, or with the doubled backslashes of a JSON or TOML
# string on Windows.
function Test-StillWired([string]$Relative) {
    $forms = @($Relative, $Relative.Replace('/', '\'), $Relative.Replace('/', '\\'))
    $files = @(foreach ($name in $LiveWiringFiles) { Join-Relative $HomeDir $name })
    foreach ($dir in $LiveWiringDirs) {
        $folder = Join-Relative $HomeDir $dir
        if (Test-Path -LiteralPath $folder -PathType Container) {
            $files += @(Get-ChildItem -LiteralPath $folder -File -Filter *.json | ForEach-Object FullName)
        }
    }
    foreach ($file in $files) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
            continue
        }
        $text = [IO.File]::ReadAllText($file)
        foreach ($form in $forms) {
            if ($text.Contains($form)) {
                return $true
            }
        }
    }
    return $false
}

# True when the OpenCode and Kilo Code plugin starts the home-relative file as a
# hook: a .py file directly in the hooks folder or one folder down, outside the
# folders and names it skips. That plugin is wired by no file naming it.
function Test-RunnerRun([string]$Relative) {
    $prefix = "$InstallDir/hooks/"
    if (-not $Relative.StartsWith($prefix, [StringComparison]::Ordinal) -or -not $Relative.EndsWith('.py', [StringComparison]::Ordinal)) {
        return $false
    }
    $parts = $Relative.Substring($prefix.Length).Split('/')
    if ($parts.Count -gt 2) {
        return $false
    }
    if ($parts.Count -eq 2 -and ($parts[0].StartsWith('.') -or $RunnerSkippedFolders -ccontains $parts[0])) {
        return $false
    }
    $name = $parts[-1]
    return -not ($name.StartsWith('_') -or $name.StartsWith('.') -or $RunnerImportedScripts -ccontains $name)
}

# Whether a line of ~/.config/agents/.upstream-kept may name a file to prune: a
# line with a "." or ".." segment, a leading "/" or a backslash could name a
# file outside the folder the run prunes, so it is skipped.
function Test-KeptEntry([string]$Path) {
    if ($Path.StartsWith('/') -or $Path.Contains('\')) {
        return $false
    }
    foreach ($segment in $Path.Split('/')) {
        if ($segment -eq '.' -or $segment -eq '..') {
            return $false
        }
    }
    return $true
}

# Removes each file under the home folder that the previous commit shipped under
# the upstream folder, or an earlier run kept, and that upstream no longer ships,
# unless a live wiring still names it, which keeps it for the next run to look at
# again.
function Sync-Tree([string]$UpstreamPrefix, [string]$HomePrefix) {
    $upstreamRoot = Join-Relative $script:Tree $UpstreamPrefix
    foreach ($relative in (Get-RelativeFileList $upstreamRoot)) {
        Copy-UpstreamFile (Join-Relative $upstreamRoot $relative) "$HomePrefix/$relative"
    }

    $candidates = [Collections.Generic.SortedSet[string]]::new([StringComparer]::Ordinal)
    if ($script:PreviousKnown) {
        $prefix = "$UpstreamPrefix/"
        foreach ($path in $script:PreviousFiles) {
            if ($path.StartsWith($prefix, [StringComparison]::Ordinal)) {
                [void]$candidates.Add($path.Substring($prefix.Length))
            }
        }
    }
    foreach ($path in $script:KeptFiles) {
        if ($path.StartsWith("$HomePrefix/", [StringComparison]::Ordinal)) {
            [void]$candidates.Add($path.Substring($HomePrefix.Length + 1))
        }
    }
    $homeRoot = Join-Relative $HomeDir $HomePrefix
    foreach ($relative in $candidates) {
        $target = Join-Relative $homeRoot $relative
        if ((Test-Path -LiteralPath (Join-Relative $upstreamRoot $relative)) -or -not (Test-Path -LiteralPath $target -PathType Leaf)) {
            continue
        }
        if (Test-StillWired "$HomePrefix/$relative") {
            Write-Action -Verb 'keep' -Relative "$HomePrefix/$relative" -Note ' (still wired)'
            $script:StillWired.Add("$HomePrefix/$relative")
            $script:KeptNext.Add("$HomePrefix/$relative")
            continue
        }
        Write-Action -Verb 'remove' -Relative "$HomePrefix/$relative"
        if (-not $DryRun) {
            Remove-InstalledFile -Target $target -Root $homeRoot
        }
    }
}

function Test-ShippedBefore([string]$Path) {
    return $script:PreviousKnown -and $script:PreviousSet.Contains($Path)
}

function Test-ShippedBeforeUnder([string]$Prefix) {
    if (-not $script:PreviousKnown) {
        return $false
    }
    foreach ($path in $script:PreviousFiles) {
        if ($path.StartsWith("$Prefix/", [StringComparison]::Ordinal)) {
            return $true
        }
    }
    return $false
}

# Removes each link or plain file directly in the installed skill HomePrefix where the upstream skill UpstreamPrefix
# ships a folder of that name, without following the link.
function Remove-LinkInPlaceOfFolder([string]$UpstreamPrefix, [string]$HomePrefix) {
    foreach ($folder in (Get-ChildItem -LiteralPath (Join-Relative $script:Tree $UpstreamPrefix) -Directory -Force)) {
        if ($folder.LinkType) {
            continue
        }
        $relative = "$HomePrefix/$($folder.Name)"
        $item = Get-Item -LiteralPath (Join-Relative $HomeDir $relative) -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.LinkType -or -not $item.PSIsContainer)) {
            Write-Action -Verb 'remove' -Relative $relative -Note ' (link replaced by folder)'
            if (-not $DryRun) {
                $item.Delete()
            }
        }
    }
}

function Sync-InstalledSkill {
    foreach ($name in (Get-VisibleNameList (Join-Relative $HomeDir "$InstallDir/skills") -Directory)) {
        if ($ReservedSkillNames -contains $name.ToLowerInvariant()) {
            continue
        }
        $upstream = ".agents/skills/$name"
        $relative = "$InstallDir/skills/$name"
        $newName = $RenamedSkills[$name]
        if ($newName -and -not (Test-Path -LiteralPath (Join-Relative $script:Tree $upstream)) -and
            (Test-Path -LiteralPath (Join-Relative $script:Tree ".agents/skills/$newName") -PathType Container) -and
            -not (Test-Path -LiteralPath (Join-Relative $HomeDir "$InstallDir/skills/$newName"))) {
            Write-Action -Verb 'remove' -Relative $relative -Note " (renamed to $newName)"
            Sync-Tree ".agents/skills/$newName" "$InstallDir/skills/$newName"
            if (-not $DryRun) {
                Remove-Item -Recurse -Force -LiteralPath (Join-Relative $HomeDir $relative)
            }
        }
        elseif (Test-Path -LiteralPath (Join-Relative $script:Tree $upstream) -PathType Container) {
            Remove-LinkInPlaceOfFolder $upstream $relative
            Sync-Tree $upstream $relative
        }
        elseif (Test-ShippedBeforeUnder $upstream) {
            Write-Action -Verb 'keep' -Relative $relative -Note ' (removed upstream, left in place)'
        }
        else {
            Write-Action -Verb 'skip' -Relative $relative -Note ' (not an upstream skill)'
        }
    }
}

function Sync-InstalledSubagent {
    foreach ($pair in $SubagentTrees) {
        $homeTree = $pair[0]
        $upstreamTree = $pair[1]
        foreach ($name in (Get-VisibleNameList (Join-Relative $HomeDir $homeTree))) {
            $upstreamFile = Join-Relative $script:Tree "$upstreamTree/$name"
            if (Test-Path -LiteralPath $upstreamFile -PathType Leaf) {
                Copy-UpstreamFile $upstreamFile "$homeTree/$name"
            }
            elseif (Test-ShippedBefore "$upstreamTree/$name") {
                Write-Action -Verb 'keep' -Relative "$homeTree/$name" -Note ' (removed upstream, left in place)'
            }
            else {
                Write-Action -Verb 'skip' -Relative "$homeTree/$name" -Note ' (not an upstream subagent)'
            }
        }
    }
}

function Read-YesAnswer([string]$Question) {
    [Console]::Out.Write("$Question [y/N] ")
    $answer = [Console]::In.ReadLine()
    return @('y', 'Y', 'yes', 'Yes', 'YES') -ccontains "$answer"
}

function Test-Interactive {
    return (-not $DryRun) -and (-not [Console]::IsInputRedirected)
}

# The folder a typed answer names, with a leading ~ read as the home directory.
function Expand-Folder([string]$Answer) {
    if ($Answer -eq '~') {
        return $HomeDir
    }
    if ($Answer.StartsWith('~/', [StringComparison]::Ordinal)) {
        return "$HomeDir/$($Answer.Substring(2))"
    }
    return $Answer
}

# The folder a value names as an absolute path: a leading ~ read as the home directory, and a relative path read
# against the current directory.
function Get-AbsoluteFolder([string]$Value) {
    return [IO.Path]::GetFullPath((Expand-Folder $Value), $PWD.ProviderPath)
}

# Offers to keep the backup folder for the next runs: as a user environment variable on Windows, in environment.d on
# Linux, and on macOS, which reads neither file, the user is told what to export.
function Save-BackupFolder([string]$Folder) {
    if ($IsWindows) {
        if (Read-YesAnswer "Save $Folder as $BackupVariable in your user environment for the next runs?") {
            [Environment]::SetEnvironmentVariable($BackupVariable, $Folder, 'User')
            "Backup: saved $BackupVariable in your user environment."
        }
        return
    }
    if ($IsMacOS) {
        "Backup: to use $Folder on the next runs, add export $BackupVariable=`"$Folder`" to your shell profile."
        return
    }
    if (-not (Read-YesAnswer "Save $Folder as $BackupVariable in ~/$BackupEnvFile for the next runs?")) {
        return
    }
    $value = $Folder
    if ($value.StartsWith("$HomeDir/", [StringComparison]::Ordinal)) {
        $value = '${HOME}' + $value.Substring($HomeDir.Length)
    }
    $file = Join-Relative $HomeDir $BackupEnvFile
    New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($file)) | Out-Null
    [IO.File]::WriteAllText($file, "$BackupVariable=$value`n")
    "Backup: saved $BackupVariable in ~/$BackupEnvFile."
}

function Copy-WrittenFileBackup {
    $folder = [Environment]::GetEnvironmentVariable($BackupVariable)
    $asked = $false
    if (-not $folder) {
        if (-not (Test-Interactive)) {
            return
        }
        [Console]::Out.Write("Backup: copy ~/$AgentsFile and ~/$ClaudeHomeDir/output-styles first? Folder for the copy (Enter skips): ")
        $folder = [Console]::In.ReadLine()
        if (-not $folder) {
            return
        }
        $asked = $true
    }
    $folder = Get-AbsoluteFolder $folder

    $found = @($BackupItems | Where-Object { Test-Path -LiteralPath (Join-Relative $HomeDir $_) })
    $target = "$folder/agents-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    if ($found.Count -eq 0) {
        "Backup: neither ~/$AgentsFile nor ~/$ClaudeHomeDir/output-styles exists, so nothing was copied."
    }
    elseif ($DryRun) {
        "Backup: would copy $($found -join ' ') from ~ to $target."
    }
    else {
        foreach ($item in $found) {
            $parent = "$target/$([IO.Path]::GetDirectoryName($item).Replace('\', '/'))"
            try {
                New-Item -ItemType Directory -Force -Path $parent | Out-Null
                Copy-Item -LiteralPath (Join-Relative $HomeDir $item) -Destination $parent -Recurse -Force
            }
            catch {
                Exit-WithError "could not back up ~/$item to $parent"
            }
        }
        "Backup: copied $($found -join ' ') from ~ to $target."
    }

    if ($asked) {
        Save-BackupFolder $folder
    }
}

# The lines of a text, without the empty one after a closing line break.
function Split-Line([string]$Text) {
    $lines = [Collections.Generic.List[string]]::new([string[]]$Text.Split("`n"))
    if ($Text.EndsWith("`n", [StringComparison]::Ordinal)) {
        $lines.RemoveAt($lines.Count - 1)
    }
    return , $lines
}

# A line without the carriage return a CRLF file leaves at its end.
function Get-PlainLine([string]$Line) {
    if ($Line.EndsWith("`r", [StringComparison]::Ordinal)) {
        return $Line.Substring(0, $Line.Length - 1)
    }
    return $Line
}

function Test-SectionHeading([string]$Line) {
    return $Line -cmatch '^(#|##|###) '
}

# The claude.ai profile text: the reply rules without their title and without
# the sections ProfileLeftOut names, with no blank line at either end.
function Get-ProfileText([string]$Rules) {
    $leftOut = @($ProfileLeftOut | ForEach-Object { "### $_" })
    $kept = [Collections.Generic.List[string]]::new()
    $skipping = $false
    $lines = Split-Line $Rules
    for ($index = 0; $index -lt $lines.Count; $index++) {
        $line = $lines[$index]
        if ($index -eq 0 -and $line.StartsWith('# ', [StringComparison]::Ordinal)) {
            continue
        }
        if (Test-SectionHeading $line) {
            $skipping = $leftOut -ccontains $line
        }
        if (-not $skipping) {
            $kept.Add($line)
        }
    }
    $first = 0
    while ($first -lt $kept.Count -and $kept[$first] -eq '') {
        $first++
    }
    $last = $kept.Count - 1
    while ($last -ge $first -and $kept[$last] -eq '') {
        $last--
    }
    if ($last -lt $first) {
        return ''
    }
    return ($kept.GetRange($first, $last - $first + 1) -join "`n") + "`n"
}

function Get-OutputStyleText([string]$Rules) {
    return "---`nname: Reply rules`ndescription: The agent-standards reply rules`nkeep-coding-instructions: true`n---`n`n$Rules"
}

# The reply rules without their title line and the blank lines after it.
function Get-RulesBody([string]$Rules) {
    $lines = Split-Line $Rules
    $first = 0
    if ($lines.Count -gt 0 -and $lines[0].StartsWith('# ', [StringComparison]::Ordinal)) {
        $first = 1
        while ($first -lt $lines.Count -and $lines[$first] -eq '') {
            $first++
        }
    }
    return [string[]]$lines.GetRange($first, $lines.Count - $first)
}

# Whether the lines hold no reply rules markers (none), exactly one begin marker above one end marker (one), or
# anything else (broken).
function Get-MarkersState([Collections.Generic.List[string]]$Lines) {
    $begins = @()
    $ends = @()
    for ($index = 0; $index -lt $Lines.Count; $index++) {
        $plain = Get-PlainLine $Lines[$index]
        if ($plain -ceq $RulesBegin) {
            $begins += $index
        }
        elseif ($plain -ceq $RulesEnd) {
            $ends += $index
        }
    }
    if ($begins.Count + $ends.Count -eq 0) {
        return 'none'
    }
    if ($begins.Count -eq 1 -and $ends.Count -eq 1 -and $begins[0] -lt $ends[0]) {
        return 'one'
    }
    return 'broken'
}

function Get-OldSectionCount([Collections.Generic.List[string]]$Lines) {
    $oldHeadings = @($OldWritingSections | ForEach-Object { "### $_" })
    return @($Lines | Where-Object { $oldHeadings -ccontains (Get-PlainLine $_) }).Count
}

# AGENTS.md with the block: in place of the block it already holds, else, when DropOld is set, in place of the
# sections OldWritingSections names, else at the end. Every line the block adds ends as the file's own first line
# does, with or without a carriage return.
function Get-AgentsText([Collections.Generic.List[string]]$Lines, [string[]]$Block, [bool]$DropOld, [bool]$Crlf) {
    $eol = if ($Crlf) { "`r" } else { '' }
    $added = [string[]]@($Block | ForEach-Object { "$_$eol" })
    $rule = [string[]]@($eol, "---$eol", $eol)
    $oldHeadings = @($OldWritingSections | ForEach-Object { "### $_" })
    $result = [Collections.Generic.List[string]]::new()
    $placed = $false
    $inBlock = $false
    $dropping = $false
    foreach ($line in $Lines) {
        $plain = Get-PlainLine $line
        if ($plain -ceq $RulesBegin) {
            if (-not $placed) {
                $result.AddRange($added)
            }
            $placed = $true
            $inBlock = $true
            continue
        }
        if ($inBlock) {
            if ($plain -ceq $RulesEnd) {
                $inBlock = $false
            }
            continue
        }
        if (Test-SectionHeading $plain) {
            if ($DropOld -and $oldHeadings -ccontains $plain) {
                if (-not $placed) {
                    $result.AddRange($added)
                    $result.AddRange($rule)
                }
                $placed = $true
                $dropping = $true
                continue
            }
            $dropping = $false
        }
        if (-not $dropping) {
            $result.Add($line)
        }
    }
    if (-not $placed) {
        $result.AddRange($rule)
        $result.AddRange($added)
    }
    return ($result -join "`n") + "`n"
}

function Write-Generated([string]$Name, [string]$Text) {
    $path = Join-Path $workspace $Name
    [IO.File]::WriteAllText($path, $Text)
    return $path
}

function Update-AgentsFile([string]$Rules) {
    $target = Join-Relative $HomeDir $AgentsFile
    if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
        "Reply rules: ~/$AgentsFile does not exist, so it got no reply rules block."
        return
    }
    $lines = Split-Line ([IO.File]::ReadAllText($target))
    $markers = Get-MarkersState $lines
    if ($markers -eq 'broken') {
        "Reply rules: ~/$AgentsFile does not hold exactly one begin marker above one end marker of the reply rules block, so it was left alone. Keep one of each, the begin marker first."
        return
    }
    $crlf = $lines.Count -gt 0 -and $lines[0].EndsWith("`r", [StringComparison]::Ordinal)
    $dropOld = $false
    $oldLeft = $false
    if ($markers -eq 'none') {
        if ((Get-OldSectionCount $lines) -gt 0) {
            if ((Test-Interactive) -and (Read-YesAnswer "Remove the old sections No AI tells and Plain, common words from ~/$($AgentsFile)? The reply rules block takes their place.")) {
                $dropOld = $true
            }
            else {
                $oldLeft = $true
            }
        }
        if (-not $DryRun) {
            $saved = "$AgentsFile.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
            Copy-Item -LiteralPath $target -Destination (Join-Relative $HomeDir $saved)
            "Reply rules: saved ~/$AgentsFile as ~/$saved before adding the block."
        }
    }
    $block = [string[]](@($RulesBegin) + (Get-RulesBody $Rules) + @($RulesEnd))
    $generated = Write-Generated 'AGENTS.md' (Get-AgentsText $lines $block $dropOld $crlf)
    Copy-UpstreamFile $generated $AgentsFile
    if ($oldLeft) {
        "Reply rules: remove the old sections No AI tells and Plain, common words from ~/$AgentsFile by hand, because the reply rules block at its end replaces them."
    }
}

function Update-OutputStyle([string]$Rules) {
    $generated = Write-Generated 'output-style.md' (Get-OutputStyleText $Rules)
    if ($OutputStyle -or (Test-Path -LiteralPath (Join-Relative $HomeDir $OutputStyleFile) -PathType Leaf)) {
        Copy-UpstreamFile $generated $OutputStyleFile
    }
    elseif ((Test-Interactive) -and (Read-YesAnswer "Write the reply rules as the Claude Code output style ~/$($OutputStyleFile)?")) {
        Copy-UpstreamFile $generated $OutputStyleFile
    }
    else {
        "Output style: ~/$OutputStyleFile was not written. Run again with -OutputStyle to write it."
    }
}

# Every copy of the reply rules this updater generates, each from the one
# source in the upstream commit. An upstream without that source gets none.
function Update-ReplyRule {
    $source = Join-Relative $script:Tree $ReplyRulesSource
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        return
    }
    $rules = [IO.File]::ReadAllText($source).Replace("`r", '')
    if (-not $rules.EndsWith("`n", [StringComparison]::Ordinal)) {
        $rules += "`n"
    }
    Copy-UpstreamFile (Write-Generated 'claude-ai-profile.md' (Get-ProfileText $rules)) $ProfileFile
    Update-AgentsFile $rules
    Update-OutputStyle $rules
}

function Write-WiringReport {
    if (-not $script:PreviousKnown) {
        'Hook wiring: the previously installed commit is unknown here, so files removed upstream were not detected'
        'and wiring changes could not be listed.'
        $WiringAdvice
        return
    }
    $changed = Get-GitOutput -GitArgument (@('-C', $script:Repo, 'diff', '--name-only', $script:PreviousCommit, $script:Commit, '--') + $WiringFiles)
    if ($null -eq $changed) {
        Exit-WithError "git diff failed between $($script:PreviousCommit) and $($script:Commit)"
    }
    if ($changed.Count -eq 0) {
        "Hook wiring: unchanged upstream since $($script:PreviousCommit)."
        return
    }
    "Hook wiring changed upstream since $($script:PreviousCommit)."
    foreach ($file in $changed) {
        "  $file"
    }
    $WiringAdvice
    "See the change with: git diff $($script:PreviousCommit) $($script:Commit) -- $($WiringFiles -join ' ')"
}

function Write-CommitRecord {
    if ($DryRun) {
        "Would record $($script:Commit) in ~/$InstallDir/.upstream-commit."
        return
    }
    [IO.File]::WriteAllText((Join-Relative $HomeDir "$InstallDir/.upstream-commit"), "$($script:Commit)`n")
    "Recorded $($script:Commit) in ~/$InstallDir/.upstream-commit."
    $kept = Join-Relative $HomeDir $KeptFile
    if ($script:KeptNext.Count -gt 0) {
        [IO.File]::WriteAllText($kept, (($script:KeptNext | ForEach-Object { "$_`n" }) -join ''))
    }
    elseif (Test-Path -LiteralPath $kept -PathType Leaf) {
        Remove-Item -LiteralPath $kept -Force
    }
}

function Sync-SkillLink {
    $hook = Join-Relative $HomeDir "$InstallDir/$SkillLinkHook"
    if ($DryRun -or -not (Test-Path -LiteralPath $hook -PathType Leaf)) {
        return
    }
    $comparer = if ($IsWindows) { [StringComparer]::OrdinalIgnoreCase } else { [StringComparer]::Ordinal }
    $folders = [Collections.Generic.HashSet[string]]::new($comparer)
    foreach ($entry in ($env:PATH -split [IO.Path]::PathSeparator)) {
        $folder = $entry.Trim('"')
        if ($folder -and [IO.Path]::IsPathFullyQualified($folder)) {
            [void]$folders.Add([IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($folder)))
        }
    }
    $python = $null
    foreach ($name in 'python3', 'python') {
        foreach ($found in @(Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
            if (-not $folders.Contains([IO.Path]::GetDirectoryName($found.Source))) {
                continue
            }
            try {
                $PSNativeCommandUseErrorActionPreference = $false
                & $found.Source -S -E -c 'import sys; sys.exit(sys.version_info < (3, 9))' *> $null
            }
            catch {
                continue
            }
            if ($LASTEXITCODE -eq 0) {
                $python = $found.Source
                break
            }
        }
        if ($python) {
            break
        }
    }
    if (-not $python) {
        'Skill links: no python3 or python of version 3.9 or newer runs here, so no skill link was refreshed.'
        return
    }
    $previousHome = $env:HOME
    $previousProfile = $env:USERPROFILE
    $previousCodexHome = $env:CODEX_HOME
    try {
        $env:HOME = $HomeDir
        $env:USERPROFILE = $HomeDir
        $env:CODEX_HOME = Join-Relative $HomeDir $CodexHomeDir
        $PSNativeCommandUseErrorActionPreference = $false
        $null | & $python -S -E $hook | Out-Null
    }
    finally {
        $env:HOME = $previousHome
        $env:USERPROFILE = $previousProfile
        $env:CODEX_HOME = $previousCodexHome
    }
    "Skill links: the Codex skills folder checked against ~/$InstallDir/skills."
}

function Test-ClaudeHookBlockLeft {
    $settings = Join-Relative $HomeDir "$ClaudeHomeDir/settings.json"
    if (-not (Test-Path -LiteralPath $settings -PathType Leaf)) {
        return $false
    }
    return [IO.File]::ReadAllText($settings).Contains($ClaudeHookMarker)
}

function Test-LinkAt([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    return ($null -ne $item) -and [bool]$item.LinkType
}

function Test-ClaudeSkillLinkLeft {
    $skills = Join-Relative $HomeDir "$ClaudeHomeDir/skills"
    if (Test-LinkAt $skills) {
        return $true
    }
    foreach ($name in (Get-VisibleNameList (Join-Relative $HomeDir "$InstallDir/skills") -Directory)) {
        if (Test-LinkAt (Join-Relative $skills $name)) {
            return $true
        }
    }
    return $false
}

function Test-ClaudeSubagentCopyLeft {
    $agents = Join-Relative $HomeDir "$ClaudeHomeDir/agents"
    foreach ($file in (Get-VisibleNameList (Join-Relative $script:Tree '.agents/agents'))) {
        if (-not $file.EndsWith('.md', [StringComparison]::Ordinal)) {
            continue
        }
        $name = $file.Substring(0, $file.Length - 3)
        if ((Test-Path -LiteralPath (Join-Relative $agents "$name/$name.md") -PathType Leaf) -or (Test-Path -LiteralPath (Join-Relative $agents "$name.md") -PathType Leaf)) {
            return $true
        }
    }
    return $false
}

function Write-ClaudeLeftover {
    $left = [Collections.Generic.List[string]]::new()
    if (Test-ClaudeHookBlockLeft) {
        $left.Add("the hooks block in ~/$ClaudeHomeDir/settings.json")
    }
    if (Test-ClaudeSkillLinkLeft) {
        $left.Add("skill links in ~/$ClaudeHomeDir/skills")
    }
    if (Test-ClaudeSubagentCopyLeft) {
        $left.Add("subagent copies in ~/$ClaudeHomeDir/agents")
    }
    if ($left.Count -eq 0) {
        return
    }
    "Claude Code: this home still holds the user-wide install made before the plugins: $($left -join ', '). No update refreshes it any more. Move it once, see `"Moving Claude Code to the plugins`" in docs/GLOBAL_SETUP.md."
}

function Write-Summary {
    $leftAlone = " Left alone: $($Counts.keep) removed upstream, $($Counts.skip) not from upstream."
    if ($DryRun) {
        "Dry run, nothing was written. Would update $($Counts.update), add $($Counts.add), remove $($Counts.remove). Unchanged $($Counts.unchanged).$leftAlone"
    }
    else {
        "Updated $($Counts.update), added $($Counts.add), removed $($Counts.remove). Unchanged $($Counts.unchanged).$leftAlone"
    }
}

if (-not (Get-Command git -CommandType Application -ErrorAction SilentlyContinue)) {
    Exit-WithError 'required command not found: git' 2
}

if (-not (Test-Path -LiteralPath (Join-Relative $HomeDir $InstallDir) -PathType Container)) {
    if (Test-Path -LiteralPath (Join-Relative $HomeDir "$LegacyInstallDir/.upstream-commit") -PathType Leaf) {
        Exit-WithError "the install at $(Join-Relative $HomeDir $LegacyInstallDir) predates $(Join-Relative $HomeDir $InstallDir); migrate it first, see `"Migrating from ~/.agents`" in docs/GLOBAL_SETUP.md"
    }
    Exit-WithError "no global install at $(Join-Relative $HomeDir $InstallDir); install it first, see docs/GLOBAL_SETUP.md"
}

$workspace = Join-Path ([IO.Path]::GetTempPath()) ('agent-standards-update-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $workspace | Out-Null

try {
    if (Test-Path -LiteralPath $Source -PathType Container) {
        $script:Repo = (Resolve-Path -LiteralPath $Source).ProviderPath
    }
    else {
        $script:Repo = Join-Path $workspace 'clone'
        if (-not (Test-GitCommand -GitArgument @('clone', '--quiet', '--filter=blob:none', $Source, $script:Repo))) {
            Exit-WithError "could not clone $Source"
        }
    }

    $head = Get-GitOutput -GitArgument @('-C', $script:Repo, 'rev-parse', '--verify', '--quiet', 'HEAD^{commit}')
    if ($null -eq $head -or $head.Count -ne 1) {
        Exit-WithError "no committed HEAD in $Source"
    }
    $script:Commit = $head[0].Trim()

    $present = @($UpstreamPaths | Where-Object { Test-GitCommand -GitArgument @('-C', $script:Repo, 'cat-file', '-e', "$($script:Commit):$_") })
    if ($present -notcontains '.agents/hooks') {
        Exit-WithError "$Source holds no .agents/hooks at $($script:Commit), so it is not an agent-standards repository"
    }

    $archive = Join-Path $workspace 'upstream.zip'
    $script:Tree = Join-Path $workspace 'tree'
    if (-not (Test-GitCommand -GitArgument (@('-C', $script:Repo, 'archive', '--format=zip', '-o', $archive, $script:Commit, '--') + $present))) {
        Exit-WithError "git archive failed at $($script:Commit)"
    }
    Expand-Archive -LiteralPath $archive -DestinationPath $script:Tree

    $script:PreviousCommit = ''
    $script:PreviousKnown = $false
    $script:PreviousFiles = [string[]]@()
    $record = Join-Relative $HomeDir "$InstallDir/.upstream-commit"
    if (Test-Path -LiteralPath $record -PathType Leaf) {
        $script:PreviousCommit = ([IO.File]::ReadAllText($record)) -replace '\s', ''
    }
    if ($script:PreviousCommit -and (Test-GitCommand -GitArgument @('-C', $script:Repo, 'cat-file', '-e', "$($script:PreviousCommit)^{commit}"))) {
        $listed = Get-GitOutput -GitArgument (@('-C', $script:Repo, '-c', 'core.quotePath=false', 'ls-tree', '-r', '--name-only', $script:PreviousCommit, '--') + $UpstreamPaths)
        if ($null -eq $listed) {
            Exit-WithError "git ls-tree failed at $($script:PreviousCommit)"
        }
        $script:PreviousFiles = $listed
        $script:PreviousKnown = $true
    }
    $script:PreviousSet = [Collections.Generic.HashSet[string]]::new($script:PreviousFiles, [StringComparer]::Ordinal)
    $script:KeptFiles = [string[]]@()
    $keptRecord = Join-Relative $HomeDir $KeptFile
    if (Test-Path -LiteralPath $keptRecord -PathType Leaf) {
        $script:KeptFiles = @([IO.File]::ReadAllLines($keptRecord) | ForEach-Object { $_.Trim() } | Where-Object { $_ -and (Test-KeptEntry $_) })
    }

    if ($DryRun) { 'agent-standards global update, dry run' } else { 'agent-standards global update' }
    "Source: $Source at $($script:Commit)"
    "Home:   $HomeDir"

    Copy-WrittenFileBackup
    Sync-Tree '.agents/hooks' "$InstallDir/hooks"
    Sync-Tree '.agents/plugin' "$InstallDir/plugin"
    Sync-Tree '.agents/instructions' "$InstallDir/instructions"
    Sync-Tree 'global/bin' "$InstallDir/bin"
    Sync-InstalledSkill
    Sync-InstalledSubagent
    Update-ReplyRule
    Write-WiringReport
    Write-CommitRecord
    Sync-SkillLink
    Write-ClaudeLeftover
    foreach ($wired in $script:StillWired) {
        $runnerNote = if (Test-RunnerRun $wired) { ' OpenCode and Kilo Code also run it as a hook on every tool call while it is there, beside the new hooks.' } else { '' }
        "WARNING: ~/$wired is still run by your hook wiring, so it was kept, and that hook stays on this old copy until you rewire it.$runnerNote The next update removes it once no wiring names it. $WiringAdvice"
    }
    Write-Summary
}
finally {
    Remove-Item -LiteralPath $workspace -Recurse -Force -ErrorAction SilentlyContinue
}
