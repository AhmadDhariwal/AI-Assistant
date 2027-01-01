#define INITGUID
#include <windows.h>
#include <fwpmu.h>
#include <stddef.h>
#include <stdio.h>

static void print_guid(const char *name, const GUID *g, int comma) {
    printf(
        "    \"%s\": \"%08lx-%04x-%04x-%02x%02x-%02x%02x%02x%02x%02x%02x\"%s\n",
        name,
        (unsigned long)g->Data1,
        (unsigned int)g->Data2,
        (unsigned int)g->Data3,
        (unsigned int)g->Data4[0],
        (unsigned int)g->Data4[1],
        (unsigned int)g->Data4[2],
        (unsigned int)g->Data4[3],
        (unsigned int)g->Data4[4],
        (unsigned int)g->Data4[5],
        (unsigned int)g->Data4[6],
        (unsigned int)g->Data4[7],
        comma ? "," : ""
    );
}

#define STRUCT_START(name, type) \
    printf("    \"%s\": {\n      \"sizeof\": %zu,\n      \"align\": %zu,\n      \"fields\": {\n", name, sizeof(type), _Alignof(type))

#define FIELD(type, field, fname, comma) \
    printf("        \"%s\": {\"offset\": %zu, \"size\": %zu}%s\n", fname, offsetof(type, field), sizeof(((type *)0)->field), comma ? "," : "")

#define STRUCT_END(comma) \
    printf("      }\n    }%s\n", comma ? "," : "")

int main(void) {
    printf("{\n");
    printf("  \"structs\": {\n");

    STRUCT_START("GUID", GUID);
    FIELD(GUID, Data1, "Data1", 1);
    FIELD(GUID, Data2, "Data2", 1);
    FIELD(GUID, Data3, "Data3", 1);
    FIELD(GUID, Data4, "Data4", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_DISPLAY_DATA0", FWPM_DISPLAY_DATA0);
    FIELD(FWPM_DISPLAY_DATA0, name, "name", 1);
    FIELD(FWPM_DISPLAY_DATA0, description, "description", 0);
    STRUCT_END(1);

    STRUCT_START("FWP_BYTE_BLOB", FWP_BYTE_BLOB);
    FIELD(FWP_BYTE_BLOB, size, "size", 1);
    FIELD(FWP_BYTE_BLOB, data, "data", 0);
    STRUCT_END(1);

    STRUCT_START("FWP_VALUE0", FWP_VALUE0);
    FIELD(FWP_VALUE0, type, "type", 1);
    FIELD(FWP_VALUE0, uint8, "uint8", 1);
    FIELD(FWP_VALUE0, uint16, "uint16", 1);
    FIELD(FWP_VALUE0, uint32, "uint32", 1);
    FIELD(FWP_VALUE0, uint64, "uint64", 1);
    FIELD(FWP_VALUE0, sid, "sid", 0);
    STRUCT_END(1);

    STRUCT_START("FWP_CONDITION_VALUE0", FWP_CONDITION_VALUE0);
    FIELD(FWP_CONDITION_VALUE0, type, "type", 1);
    FIELD(FWP_CONDITION_VALUE0, uint8, "uint8", 1);
    FIELD(FWP_CONDITION_VALUE0, uint16, "uint16", 1);
    FIELD(FWP_CONDITION_VALUE0, uint32, "uint32", 1);
    FIELD(FWP_CONDITION_VALUE0, uint64, "uint64", 1);
    FIELD(FWP_CONDITION_VALUE0, sid, "sid", 1);
    FIELD(FWP_CONDITION_VALUE0, rangeValue, "rangeValue", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_FILTER_CONDITION0", FWPM_FILTER_CONDITION0);
    FIELD(FWPM_FILTER_CONDITION0, fieldKey, "fieldKey", 1);
    FIELD(FWPM_FILTER_CONDITION0, matchType, "matchType", 1);
    FIELD(FWPM_FILTER_CONDITION0, conditionValue, "conditionValue", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_ACTION0", FWPM_ACTION0);
    FIELD(FWPM_ACTION0, type, "type", 1);
    FIELD(FWPM_ACTION0, filterType, "filterType", 1);
    FIELD(FWPM_ACTION0, calloutKey, "calloutKey", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_SESSION0", FWPM_SESSION0);
    FIELD(FWPM_SESSION0, sessionKey, "sessionKey", 1);
    FIELD(FWPM_SESSION0, displayData, "displayData", 1);
    FIELD(FWPM_SESSION0, flags, "flags", 1);
    FIELD(FWPM_SESSION0, txnWaitTimeoutInMSec, "txnWaitTimeoutInMSec", 1);
    FIELD(FWPM_SESSION0, processId, "processId", 1);
    FIELD(FWPM_SESSION0, sid, "sid", 1);
    FIELD(FWPM_SESSION0, username, "username", 1);
    FIELD(FWPM_SESSION0, kernelMode, "kernelMode", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_PROVIDER0", FWPM_PROVIDER0);
    FIELD(FWPM_PROVIDER0, providerKey, "providerKey", 1);
    FIELD(FWPM_PROVIDER0, displayData, "displayData", 1);
    FIELD(FWPM_PROVIDER0, flags, "flags", 1);
    FIELD(FWPM_PROVIDER0, providerData, "providerData", 1);
    FIELD(FWPM_PROVIDER0, serviceName, "serviceName", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_SUBLAYER0", FWPM_SUBLAYER0);
    FIELD(FWPM_SUBLAYER0, subLayerKey, "subLayerKey", 1);
    FIELD(FWPM_SUBLAYER0, displayData, "displayData", 1);
    FIELD(FWPM_SUBLAYER0, flags, "flags", 1);
    FIELD(FWPM_SUBLAYER0, providerKey, "providerKey", 1);
    FIELD(FWPM_SUBLAYER0, providerData, "providerData", 1);
    FIELD(FWPM_SUBLAYER0, weight, "weight", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_FILTER0", FWPM_FILTER0);
    FIELD(FWPM_FILTER0, filterKey, "filterKey", 1);
    FIELD(FWPM_FILTER0, displayData, "displayData", 1);
    FIELD(FWPM_FILTER0, flags, "flags", 1);
    FIELD(FWPM_FILTER0, providerKey, "providerKey", 1);
    FIELD(FWPM_FILTER0, providerData, "providerData", 1);
    FIELD(FWPM_FILTER0, layerKey, "layerKey", 1);
    FIELD(FWPM_FILTER0, subLayerKey, "subLayerKey", 1);
    FIELD(FWPM_FILTER0, weight, "weight", 1);
    FIELD(FWPM_FILTER0, numFilterConditions, "numFilterConditions", 1);
    FIELD(FWPM_FILTER0, filterCondition, "filterCondition", 1);
    FIELD(FWPM_FILTER0, action, "action", 1);
    FIELD(FWPM_FILTER0, rawContext, "rawContext", 1);
    FIELD(FWPM_FILTER0, providerContextKey, "providerContextKey", 1);
    FIELD(FWPM_FILTER0, reserved, "reserved", 1);
    FIELD(FWPM_FILTER0, filterId, "filterId", 1);
    FIELD(FWPM_FILTER0, effectiveWeight, "effectiveWeight", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_FILTER_ENUM_TEMPLATE0", FWPM_FILTER_ENUM_TEMPLATE0);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, providerKey, "providerKey", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, layerKey, "layerKey", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, enumType, "enumType", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, flags, "flags", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, providerContextTemplate, "providerContextTemplate", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, numFilterConditions, "numFilterConditions", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, filterCondition, "filterCondition", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, actionMask, "actionMask", 1);
    FIELD(FWPM_FILTER_ENUM_TEMPLATE0, calloutKey, "calloutKey", 0);
    STRUCT_END(1);

    STRUCT_START("FWPM_SUBLAYER_ENUM_TEMPLATE0", FWPM_SUBLAYER_ENUM_TEMPLATE0);
    FIELD(FWPM_SUBLAYER_ENUM_TEMPLATE0, providerKey, "providerKey", 0);
    STRUCT_END(0);

    printf("  },\n");
    printf("  \"constants\": {\n");
    printf("    \"FWPM_SESSION_FLAG_DYNAMIC\": %u,\n", (unsigned int)FWPM_SESSION_FLAG_DYNAMIC);
    printf("    \"FWPM_PROVIDER_FLAG_PERSISTENT\": %u,\n", (unsigned int)FWPM_PROVIDER_FLAG_PERSISTENT);
    printf("    \"FWPM_SUBLAYER_FLAG_PERSISTENT\": %u,\n", (unsigned int)FWPM_SUBLAYER_FLAG_PERSISTENT);
    printf("    \"FWPM_FILTER_FLAG_PERSISTENT\": %u,\n", (unsigned int)FWPM_FILTER_FLAG_PERSISTENT);
    printf("    \"FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT\": %u,\n", (unsigned int)FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT);
    printf("    \"FWP_ACTION_BLOCK\": %u,\n", (unsigned int)FWP_ACTION_BLOCK);
    printf("    \"FWP_ACTION_PERMIT\": %u,\n", (unsigned int)FWP_ACTION_PERMIT);
    printf("    \"FWP_MATCH_EQUAL\": %u,\n", (unsigned int)FWP_MATCH_EQUAL);
    printf("    \"FWP_UINT8\": %u,\n", (unsigned int)FWP_UINT8);
    printf("    \"FWP_UINT16\": %u,\n", (unsigned int)FWP_UINT16);
    printf("    \"FWP_UINT32\": %u,\n", (unsigned int)FWP_UINT32);
    printf("    \"FWP_UINT64\": %u,\n", (unsigned int)FWP_UINT64);
    printf("    \"FWP_SID\": %u,\n", (unsigned int)FWP_SID);
    printf("    \"FWPM_GENERIC_READ\": %u,\n", (unsigned int)FWPM_GENERIC_READ);
    printf("    \"FWPM_GENERIC_ALL\": %u,\n", (unsigned int)FWPM_GENERIC_ALL);
    printf("    \"FWP_E_FILTER_NOT_FOUND\": %u,\n", (unsigned int)FWP_E_FILTER_NOT_FOUND);
    printf("    \"FWP_E_PROVIDER_NOT_FOUND\": %u,\n", (unsigned int)FWP_E_PROVIDER_NOT_FOUND);
    printf("    \"FWP_E_SUBLAYER_NOT_FOUND\": %u\n", (unsigned int)FWP_E_SUBLAYER_NOT_FOUND);
    printf("  },\n");

    printf("  \"guids\": {\n");
    print_guid("FWPM_LAYER_ALE_AUTH_CONNECT_V4", &FWPM_LAYER_ALE_AUTH_CONNECT_V4, 1);
    print_guid("FWPM_LAYER_ALE_AUTH_CONNECT_V6", &FWPM_LAYER_ALE_AUTH_CONNECT_V6, 1);
    print_guid("FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V4", &FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V4, 1);
    print_guid("FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V6", &FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V6, 1);
    print_guid("FWPM_LAYER_ALE_AUTH_LISTEN_V4", &FWPM_LAYER_ALE_AUTH_LISTEN_V4, 1);
    print_guid("FWPM_LAYER_ALE_AUTH_LISTEN_V6", &FWPM_LAYER_ALE_AUTH_LISTEN_V6, 1);
    print_guid("FWPM_CONDITION_ALE_PACKAGE_ID", &FWPM_CONDITION_ALE_PACKAGE_ID, 1);
    print_guid("FWPM_CONDITION_IP_LOCAL_ADDRESS", &FWPM_CONDITION_IP_LOCAL_ADDRESS, 1);
    print_guid("FWPM_CONDITION_IP_REMOTE_ADDRESS", &FWPM_CONDITION_IP_REMOTE_ADDRESS, 1);
    print_guid("FWPM_CONDITION_IP_PROTOCOL", &FWPM_CONDITION_IP_PROTOCOL, 1);
    print_guid("FWPM_CONDITION_IP_REMOTE_PORT", &FWPM_CONDITION_IP_REMOTE_PORT, 0);
    printf("  }\n");
    printf("}\n");
    return 0;
}
