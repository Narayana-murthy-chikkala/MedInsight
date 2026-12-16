param([string]$DesktopBin = 'C:/Program Files/Microsoft Power BI Desktop/bin')

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$definition = Join-Path $root 'dashboards/MedInsight.SemanticModel/definition'

foreach ($dll in 'Microsoft.AnalysisServices.Server.Core.dll', 'Microsoft.AnalysisServices.Server.Tabular.dll', 'Microsoft.PowerBI.Tabular.dll') {
    $null = [Reflection.Assembly]::LoadFrom((Join-Path $DesktopBin $dll))
}

function Assert-Model($ok, [string]$message) {
    if (-not $ok) { throw $message }
}

function Normalize-Expression([string]$expression) {
    return (($expression -split '\r?\n' | ForEach-Object { $_.Trim() } | Where-Object { $_ }) -join "\n")
}

$database = [Microsoft.AnalysisServices.Tabular.TmdlSerializer]::DeserializeDatabaseFromFolder($definition)
$model = $database.Model
$contracts = Get-Content -LiteralPath (Join-Path $root 'dashboards/power_query.pq') -Raw
$blocks = [regex]::Matches($contracts, '(?ms)^// Query: ([^\r\n]+)\r?\n(.*?)(?=^// Query: |\z)')
$m = @{}
foreach ($block in $blocks) { $m[$block.Groups[1].Value] = $block.Groups[2].Value }
$typeMap = @{ 'type text' = 'String'; 'type date' = 'DateTime'; 'type logical' = 'Boolean'; 'Int64.Type' = 'Int64'; 'Currency.Type' = 'Decimal'; 'type number' = 'Double' }
Assert-Model ($model.Tables.Count -eq 14) 'Expected 14 deserialized tables.'
foreach ($table in $model.Tables) {
    Assert-Model ($table.Partitions.Count -eq 1 -and $table.Partitions[0].Mode.ToString() -eq 'Import') "Invalid Import partition on $($table.Name)."
    Assert-Model ((Normalize-Expression $table.Partitions[0].Source.Expression) -ceq (Normalize-Expression $m[$table.Name])) "Power Query differs on $($table.Name)."
    $fields = [regex]::Matches($m[$table.Name], '\{"([a-z0-9_]+)",\s*([^}]+)\}')
    Assert-Model ($table.Columns.Count -eq $fields.Count) "Column count differs on $($table.Name)."
    foreach ($field in $fields) {
        $column = $table.Columns[$field.Groups[1].Value]
        Assert-Model ($null -ne $column -and $column.DataType.ToString() -eq $typeMap[$field.Groups[2].Value]) "Column type differs on $($table.Name)."
        if ($column.DataType.ToString() -eq 'DateTime') {
            Assert-Model ($column.Annotations['UnderlyingDateTimeDataType'].Value -eq 'Date') "Date annotation missing on $($table.Name)."
        }
    }
}
Assert-Model ($model.Tables['Dim Date'].DataCategory -ceq 'Time' -and $model.Tables['Dim Date'].Columns['calendar_date'].IsKey) 'Date table marking differs.'
foreach ($name in 'PgServer', 'PgDatabase', 'fxMedInsightView') {
    Assert-Model ((Normalize-Expression $model.Expressions[$name].Expression) -ceq (Normalize-Expression $m[$name])) "Shared M expression differs on $name."
}

$expectedRelationships = Import-Csv -LiteralPath (Join-Path $root 'dashboards/relationships.csv')
$relationKeys = @{}
foreach ($relation in $model.Relationships) {
    Assert-Model ($relation.IsActive -and $relation.FromCardinality.ToString() -eq 'Many' -and $relation.ToCardinality.ToString() -eq 'One' -and $relation.CrossFilteringBehavior.ToString() -eq 'OneDirection') 'Expected active single-direction one-to-many relationships.'
    $key = "$($relation.ToColumn.Table.Name)|$($relation.ToColumn.Name)|$($relation.FromColumn.Table.Name)|$($relation.FromColumn.Name)"
    Assert-Model (-not $relationKeys.ContainsKey($key)) "Duplicate relationship $key."
    $relationKeys[$key] = $true
}
Assert-Model ($relationKeys.Count -eq 32 -and $expectedRelationships.Count -eq 32) 'Expected 32 relationships.'
foreach ($row in $expectedRelationships) {
    Assert-Model ($relationKeys.ContainsKey("$($row.dimension)|$($row.dimension_key)|$($row.fact)|$($row.fact_key)")) 'Relationship differs from the model contract.'
}

$catalog = Get-Content -LiteralPath (Join-Path $root 'dashboards/measures.dax') -Raw
$expectedMeasures = [regex]::Matches($catalog, "(?ms)^[ `t]*MEASURE '([^']+)'\[([^]]+)\]\s*=(.*?)(?=^[ `t]*MEASURE |^EVALUATE|\z)")
$count = ($model.Tables | ForEach-Object { $_.Measures.Count } | Measure-Object -Sum).Sum
Assert-Model ($count -eq 72 -and $expectedMeasures.Count -eq 72) 'Expected 72 measures.'
foreach ($match in $expectedMeasures) {
    $measure = $model.Tables[$match.Groups[1].Value].Measures[$match.Groups[2].Value]
    Assert-Model ($null -ne $measure -and (Normalize-Expression $measure.Expression) -ceq (Normalize-Expression $match.Groups[3].Value)) "DAX expression differs for $($match.Groups[2].Value)."
    Assert-Model (-not [string]::IsNullOrWhiteSpace($measure.DisplayFolder)) "Missing display folder for $($measure.Name)."
    if ($measure.Name -notlike '*Coverage Status') {
        Assert-Model (-not [string]::IsNullOrWhiteSpace($measure.FormatString)) "Missing format string for $($measure.Name)."
    }
}

$report = [ordered]@{
    status = 'passed'
    validation = 'Deserialized using the Microsoft Tabular model serializer from installed Power BI Desktop'
    compatibility_level = $database.CompatibilityLevel
    import_partitions = $model.Tables.Count
    relationships = $model.Relationships.Count
    exact_measure_expressions = $count
    dax_engine_execution = 'not_run'
}
$report | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'reports/local_postgresql/power_bi_tmdl_validation.json') -Encoding UTF8
Write-Output "Microsoft TMDL deserialization passed for 14 Import tables, 32 relationships, and 72 exact DAX expressions."
