#define PRESET(name) meshtastic_Config_LoRaConfig_ModemPreset_##name
static inline float bwCodeToKHz(uint16_t bwCode)
{
    if (bwCode == 8)
        return 7.8f;
    if (bwCode == 10)
        return 10.4f;
    if (bwCode == 16)
        return 15.6f;
    if (bwCode == 21)
        return 20.8f;
    if (bwCode == 31)
        return 31.25f;
    if (bwCode == 42)
        return 41.7f;
    if (bwCode == 62)
        return 62.5f;
    if (bwCode == 200)
        return 203.125f;
    if (bwCode == 400)
        return 406.25f;
    if (bwCode == 800)
        return 812.5f;
    if (bwCode == 1600)
        return 1625.0f;
    return (float)bwCode;
}
static inline void modemPresetToParams(meshtastic_Config_LoRaConfig_ModemPreset preset, bool wideLora, float &bwKHz, uint8_t &sf,
                                       uint8_t &cr)
{
    switch (preset) {
    case PRESET(SHORT_TURBO):
        bwKHz = wideLora ? 1625.0f : 500.0f;
        cr = 5;
        sf = 7;
        break;
    case PRESET(SHORT_FAST):
        bwKHz = wideLora ? 812.5f : 250.0f;
        cr = 5;
        sf = 7;
        break;
    case PRESET(SHORT_SLOW):
        bwKHz = wideLora ? 812.5f : 250.0f;
        cr = 5;
        sf = 8;
        break;
    case PRESET(MEDIUM_FAST):
        bwKHz = wideLora ? 812.5f : 250.0f;
        cr = 5;
        sf = 9;
        break;
    case PRESET(MEDIUM_SLOW):
        bwKHz = wideLora ? 812.5f : 250.0f;
        cr = 5;
        sf = 10;
        break;
    case PRESET(MEDIUM_TURBO):
        bwKHz = wideLora ? 1625.0f : 500.0f;
        cr = 5;
        sf = 9;
        break;
    case PRESET(LONG_TURBO):
        bwKHz = wideLora ? 1625.0f : 500.0f;
        cr = 8;
        sf = 11;
        break;
    case PRESET(LONG_MODERATE):
        bwKHz = wideLora ? 406.25f : 125.0f;
        cr = 8;
        sf = 11;
        break;
    case PRESET(LONG_SLOW):
        bwKHz = wideLora ? 406.25f : 125.0f;
        cr = 8;
        sf = 12;
        break;
    case PRESET(LITE_FAST):
        bwKHz = 125;
        cr = 5;
        sf = 9;
        break;
    case PRESET(LITE_SLOW):
        bwKHz = 125;
        cr = 5;
        sf = 10;
        break;
    case PRESET(NARROW_FAST):
        bwKHz = 62.5f;
        cr = 6;
        sf = 7;
        break;
    case PRESET(NARROW_SLOW):
        bwKHz = 62.5f;
        cr = 6;
        sf = 8;
        break;
    case PRESET(TINY_FAST):
        bwKHz = 15.6f;
        cr = 5;
        sf = 7;
        break;
    case PRESET(TINY_SLOW):
        bwKHz = 15.6f;
        cr = 6;
        sf = 8;
        break;
    default: // LONG_FAST (or illegal)
        bwKHz = wideLora ? 812.5f : 250.0f;
        cr = 5;
        sf = 11;
        break;
    }
}
