// Compile-time ABI verification for the structures wtpy mirrors through ctypes.
//
// The assertions below are the C++ form of
// tests/integration/abi/golden_abi_wondertrader_v0_9_9.json.  Compiling this
// translation unit is the only way to prove that the golden offsets are what a
// C++ compiler actually produces for the WonderTrader headers - Python-side
// tests alone can agree with each other and still be wrong.
//
// Build (Linux / macOS / WSL):
//   g++ -std=c++17 -I "$WONDERTRADER_SRC/src/Includes" abi_static_assert.cpp
// Build (Windows, Visual Studio developer prompt):
//   cl /std:c++17 /I "%WONDERTRADER_SRC%\src\Includes" abi_static_assert.cpp
//
// Run without arguments to print the observed layout; any layout drift fails the
// build, so a successful compile is already the assertion.
#include <cstddef>
#include <cstdint>
#include <cstdio>

#include "WTSStruct.h"  // resolved through -I <wondertrader>/src/Includes

// Every record lives in namespace wtp; naming it once keeps the assertions
// readable and makes an accidental namespace change a compile error here.
using namespace wtp;

// --- base types -----------------------------------------------------------
static_assert(sizeof(WTSBSDirectType) == 4, "WTSBSDirectType must stay 32-bit");
static_assert(sizeof(WTSTransType) == 4, "WTSTransType must stay 32-bit");
static_assert(sizeof(WTSOrdDetailType) == 4, "WTSOrdDetailType must stay 32-bit");
static_assert(sizeof(int64_t) == 8, "ABI requires 64-bit int64_t");
static_assert(sizeof(double) == 8, "ABI requires 64-bit double");

// --- size and alignment ---------------------------------------------------
static_assert(sizeof(WTSTickStruct) == 512, "WTSTickStruct size drifted");
static_assert(sizeof(WTSBarStruct) == 88, "WTSBarStruct size drifted");
static_assert(sizeof(WTSOrdQueStruct) == 280, "WTSOrdQueStruct size drifted");
static_assert(sizeof(WTSOrdDtlStruct) == 96, "WTSOrdDtlStruct size drifted");
static_assert(sizeof(WTSTransStruct) == 112, "WTSTransStruct size drifted");

static_assert(alignof(WTSOrdQueStruct) == 8, "WTSOrdQueStruct alignment drifted");
static_assert(alignof(WTSOrdDtlStruct) == 8, "WTSOrdDtlStruct alignment drifted");
static_assert(alignof(WTSTransStruct) == 8, "WTSTransStruct alignment drifted");

// --- WTSBarStruct ---------------------------------------------------------
// The last two members are anonymous unions (hold/bid, add/ask); each union is a
// single double, so both alias names must land on the same offset.
static_assert(offsetof(WTSBarStruct, date) == 0, "Bar.date offset");
static_assert(offsetof(WTSBarStruct, reserve_) == 4, "Bar.reserve_ offset");
static_assert(offsetof(WTSBarStruct, time) == 8, "Bar.time offset");
static_assert(offsetof(WTSBarStruct, open) == 16, "Bar.open offset");
static_assert(offsetof(WTSBarStruct, high) == 24, "Bar.high offset");
static_assert(offsetof(WTSBarStruct, low) == 32, "Bar.low offset");
static_assert(offsetof(WTSBarStruct, close) == 40, "Bar.close offset");
static_assert(offsetof(WTSBarStruct, settle) == 48, "Bar.settle offset");
static_assert(offsetof(WTSBarStruct, money) == 56, "Bar.money offset");
static_assert(offsetof(WTSBarStruct, vol) == 64, "Bar.vol offset");
static_assert(offsetof(WTSBarStruct, hold) == 72, "Bar.hold offset");
static_assert(offsetof(WTSBarStruct, bid) == 72, "Bar.bid alias offset");
static_assert(offsetof(WTSBarStruct, add) == 80, "Bar.add offset");
static_assert(offsetof(WTSBarStruct, ask) == 80, "Bar.ask alias offset");

// Field widths, so a type change cannot hide behind matching offsets.
static_assert(sizeof(((WTSBarStruct*)nullptr)->date) == sizeof(uint32_t), "Bar.date width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->reserve_) == sizeof(uint32_t), "Bar.reserve_ width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->time) == sizeof(uint64_t), "Bar.time width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->open) == sizeof(double), "Bar.open width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->high) == sizeof(double), "Bar.high width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->low) == sizeof(double), "Bar.low width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->close) == sizeof(double), "Bar.close width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->settle) == sizeof(double), "Bar.settle width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->money) == sizeof(double), "Bar.money width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->vol) == sizeof(double), "Bar.vol width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->hold) == sizeof(double), "Bar.hold width");
static_assert(sizeof(((WTSBarStruct*)nullptr)->add) == sizeof(double), "Bar.add width");
static_assert(alignof(WTSBarStruct) == 8, "WTSBarStruct alignment drifted");

// --- WTSOrdQueStruct ------------------------------------------------------
static_assert(offsetof(WTSOrdQueStruct, exchg) == 0, "OrdQue.exchg offset");
static_assert(offsetof(WTSOrdQueStruct, code) == 16, "OrdQue.code offset");
static_assert(offsetof(WTSOrdQueStruct, trading_date) == 48, "OrdQue.trading_date offset");
static_assert(offsetof(WTSOrdQueStruct, action_date) == 52, "OrdQue.action_date offset");
static_assert(offsetof(WTSOrdQueStruct, action_time) == 56, "OrdQue.action_time offset");
static_assert(offsetof(WTSOrdQueStruct, side) == 60, "OrdQue.side offset");
static_assert(offsetof(WTSOrdQueStruct, price) == 64, "OrdQue.price offset");
static_assert(offsetof(WTSOrdQueStruct, order_items) == 72, "OrdQue.order_items offset");
static_assert(offsetof(WTSOrdQueStruct, qsize) == 76, "OrdQue.qsize offset");
static_assert(offsetof(WTSOrdQueStruct, volumes) == 80, "OrdQue.volumes offset");
static_assert(sizeof(((WTSOrdQueStruct*)nullptr)->volumes) == sizeof(uint32_t) * 50,
              "OrdQue.volumes must be uint32_t[50]");

// --- WTSOrdDtlStruct ------------------------------------------------------
static_assert(offsetof(WTSOrdDtlStruct, exchg) == 0, "OrdDtl.exchg offset");
static_assert(offsetof(WTSOrdDtlStruct, code) == 16, "OrdDtl.code offset");
static_assert(offsetof(WTSOrdDtlStruct, trading_date) == 48, "OrdDtl.trading_date offset");
static_assert(offsetof(WTSOrdDtlStruct, action_date) == 52, "OrdDtl.action_date offset");
static_assert(offsetof(WTSOrdDtlStruct, action_time) == 56, "OrdDtl.action_time offset");
static_assert(offsetof(WTSOrdDtlStruct, index) == 64, "OrdDtl.index offset");
static_assert(offsetof(WTSOrdDtlStruct, price) == 72, "OrdDtl.price offset");
static_assert(offsetof(WTSOrdDtlStruct, volume) == 80, "OrdDtl.volume offset");
static_assert(offsetof(WTSOrdDtlStruct, side) == 84, "OrdDtl.side offset");
static_assert(offsetof(WTSOrdDtlStruct, otype) == 88, "OrdDtl.otype offset");

// --- WTSTransStruct -------------------------------------------------------
static_assert(offsetof(WTSTransStruct, exchg) == 0, "Trans.exchg offset");
static_assert(offsetof(WTSTransStruct, code) == 16, "Trans.code offset");
static_assert(offsetof(WTSTransStruct, trading_date) == 48, "Trans.trading_date offset");
static_assert(offsetof(WTSTransStruct, action_date) == 52, "Trans.action_date offset");
static_assert(offsetof(WTSTransStruct, action_time) == 56, "Trans.action_time offset");
static_assert(offsetof(WTSTransStruct, index) == 64, "Trans.index offset");
static_assert(offsetof(WTSTransStruct, ttype) == 72, "Trans.ttype offset");
static_assert(offsetof(WTSTransStruct, side) == 76, "Trans.side offset");
static_assert(offsetof(WTSTransStruct, price) == 80, "Trans.price offset");
static_assert(offsetof(WTSTransStruct, volume) == 88, "Trans.volume offset");
static_assert(offsetof(WTSTransStruct, askorder) == 96, "Trans.askorder offset");
static_assert(offsetof(WTSTransStruct, bidorder) == 104, "Trans.bidorder offset");

int main() {
    std::printf("WTSTickStruct   size=%zu\n", sizeof(WTSTickStruct));
    std::printf("WTSBarStruct    size=%zu money@%zu hold@%zu add@%zu\n",
                sizeof(WTSBarStruct),
                offsetof(WTSBarStruct, money),
                offsetof(WTSBarStruct, hold),
                offsetof(WTSBarStruct, add));
    std::printf("WTSOrdQueStruct size=%zu volumes@%zu qsize@%zu\n",
                sizeof(WTSOrdQueStruct),
                offsetof(WTSOrdQueStruct, volumes),
                offsetof(WTSOrdQueStruct, qsize));
    std::printf("WTSOrdDtlStruct size=%zu index@%zu price@%zu\n",
                sizeof(WTSOrdDtlStruct),
                offsetof(WTSOrdDtlStruct, index),
                offsetof(WTSOrdDtlStruct, price));
    std::printf("WTSTransStruct  size=%zu index@%zu price@%zu askorder@%zu bidorder@%zu\n",
                sizeof(WTSTransStruct),
                offsetof(WTSTransStruct, index),
                offsetof(WTSTransStruct, price),
                offsetof(WTSTransStruct, askorder),
                offsetof(WTSTransStruct, bidorder));
    std::printf("ABI static_assert suite: OK\n");
    return 0;
}
