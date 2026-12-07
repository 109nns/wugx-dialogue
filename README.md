# WUGX Dialogue

Home Assistant integration for recording XiaoYu dialogue and synchronizing recent turns to a WUGX e-paper display.

## HACS

Add this repository as a custom HACS repository with type **Integration**:

`https://github.com/109nns/wugx-dialogue`

After installation, add the integration to `configuration.yaml`:

```yaml
wugx_dialogue:
  sync_action: wugx_epaper_sync_dialogue
  retention_days: 30
```

Restart Home Assistant after changing the configuration.
