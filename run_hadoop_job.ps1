$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$root = $env:HADOOP_HOME
if (-not $root) { $root = "C:\hadoop" }
$hadoop = Join-Path $root "bin\hadoop.cmd"
$hdfs = Join-Path $root "bin\hdfs.cmd"

$fs = (& $hdfs getconf -confKey fs.defaultFS | Select-Object -Last 1).Trim()
if ($LASTEXITCODE -ne 0 -or $fs -notlike "hdfs://*") {
    throw "Check fs.defaultFS in core-site.xml."
}

$lib = Join-Path $root "share\hadoop\tools\lib"
$jar = Get-ChildItem $lib -Filter "hadoop-streaming-*.jar" | Select-Object -First 1
if (-not $jar) { throw "Streaming JAR not found." }

foreach ($file in @("mapper.py", "reducer.py")) {
    if (-not (Test-Path $file)) { throw "Missing $file" }
}
python --version
if ($LASTEXITCODE -ne 0) { throw "Python unavailable." }

& $hdfs dfs -mkdir -p /retail/input
& $hdfs dfs -put -f retail_sales.csv /retail/input/
& $hdfs dfs -test -e "/retail/input/retail_sales.csv"
if ($LASTEXITCODE -ne 0) { throw "HDFS input missing." }

$stamp = Get-Date -Format "yyyyMMdd-HHmmss-fff"
$output = "/retail/output-$stamp"
$jobArgs = @(
    "jar", $jar.FullName,
    "-D", "mapreduce.framework.name=local",
    "-D", "fs.defaultFS=$fs",
    "-D", "mapreduce.job.reduces=1",
    "-files", "mapper.py,reducer.py",
    "-input", "/retail/input/retail_sales.csv",
    "-output", $output,
    "-mapper", "python mapper.py",
    "-reducer", "python reducer.py"
)
& $hadoop @jobArgs
if ($LASTEXITCODE -ne 0) {
    throw "MapReduce failed. Inspect the job output."
}
& $hdfs dfs -ls $output
& $hdfs dfs -test -e "$output/_SUCCESS"
if ($LASTEXITCODE -ne 0) { throw "Missing _SUCCESS." }

& $hdfs dfs -get -f "$output/part-00000" "results.txt"
if ($LASTEXITCODE -ne 0) {
    throw "Unable to retrieve results."
}
Write-Host "MapReduce completed: $output"
Write-Host "Local result: results.txt"
