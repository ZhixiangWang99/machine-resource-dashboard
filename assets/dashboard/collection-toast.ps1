# Copyright 2026 MachineBoard contributors
# SPDX-License-Identifier: Apache-2.0
$ErrorActionPreference = 'Stop'
$message = [Console]::In.ReadToEnd() | ConvertFrom-Json
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text></text><text></text></binding></visual></toast>')
$texts = $xml.GetElementsByTagName('text')
[void]$texts.Item(0).AppendChild($xml.CreateTextNode($message.title))
[void]$texts.Item(1).AppendChild($xml.CreateTextNode($message.body))
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$toast.Tag = [string]$message.id
$toast.Group = 'MachineBoard'
$null = [Windows.UI.Notifications.NotificationSetting, Windows.UI.Notifications, ContentType=WindowsRuntime]
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe')
if ($null -ne $notifier.Setting -and $notifier.Setting -ne 'Enabled') { throw 'Windows notifications disabled' }
$notifier.Show($toast)
