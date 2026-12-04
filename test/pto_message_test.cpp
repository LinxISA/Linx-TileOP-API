#include <array>
#include <cassert>
#include <cstddef>
#include <cstdint>

// One receiver with a single queue slot. The scripted failures and hooks let
// the tests observe the queue, snapshot, BWE waits, and caller's output on
// either side of ACK.
namespace {
constexpr uint32_t endpoint = 0xa1234567u;
constexpr uint64_t final_seq = UINT64_C(0xffffffffffff);

struct Mailbox {
    std::array<uint64_t, 10> staging{}, payload{};
    uint64_t control = 0, token = UINT64_C(1) << 48, echo = 0;
    unsigned tx = 0, rx = 0, ack = 0, claims = 0, ack_attempts = 0, releases = 0;
    unsigned waits = 0, sends = 0;
    unsigned ack_error = 0, release_error = 0;
    bool queued = false, owned = false, consumed = false;
    void (*on_claim)() = nullptr;
    void (*on_wait)() = nullptr;
    void (*on_send)() = nullptr;
} bank;
} // namespace

static inline void linx_msgb_io_stage(unsigned index, uint64_t value) {
    bank.staging.at(index) = value;
}
static inline void linx_msgb_io_send(uint64_t control) {
    if (bank.on_send)
        bank.on_send();
    ++bank.sends;
    assert(static_cast<uint32_t>(control) == endpoint && (control >> 32) <= 10);
    if (bank.queued) {
        bank.tx = 4; // BUSY
        return;
    }
    bank.payload = bank.staging;
    bank.control = control;
    bank.queued = true;
    bank.tx = 1;
}
static inline void linx_msgb_io_wait_event(void) {
    ++bank.waits;
    if (bank.on_wait)
        bank.on_wait();
}
static inline uint64_t linx_msgb_io_load(unsigned index) {
    assert(bank.owned && index < (bank.control >> 32));
    return bank.payload.at(index);
}
static inline uint64_t linx_msgb_io_read(unsigned reg) {
    switch (reg) {
    case 0x83c: return bank.rx | (bank.owned ? 0x100u : 0u) |
                       (bank.consumed ? 0x200u : 0u) |
                       (bank.owned ? (bank.control >> 32) << 12 : 0u);
    case 0x83d: assert(bank.owned); return bank.token;
    case 0x83e: case 0x83f: assert(bank.owned); return 1;
    case 0x840: assert(bank.owned); return bank.control;
    case 0x843: return 0x100 | bank.ack;
    case 0x844: return bank.echo;
    case 0x845: case 0x846: return 1;
    case 0x847: return 0x100 | bank.tx;
    case 0x848: return endpoint;
    default: assert(false); return 0;
    }
}
static inline void linx_msgb_io_write(unsigned reg, uint64_t value) {
    switch (reg) {
    case 0x83b:
        assert(value == 1);
        if (bank.on_claim)
            bank.on_claim();
        ++bank.claims;
        if (bank.owned) bank.rx = 4;
        else if (!bank.queued) bank.rx = 3;
        else if ((bank.token & final_seq) == final_seq) bank.rx = 11;
        else {
            bank.owned = true;
            ++bank.token;
            bank.rx = 1;
        }
        break;
    case 0x842:
        assert(bank.owned && value == bank.token);
        ++bank.ack_attempts;
        bank.echo = value;
        bank.ack = bank.ack_error;
        if (bank.ack == 0) {
            bank.queued = false;
            bank.consumed = true;
            bank.ack = 1;
        }
        break;
    case 0x841:
        assert(bank.owned && value == bank.token);
        ++bank.releases;
        if (bank.release_error) {
            bank.rx = bank.release_error;
        } else if (!bank.consumed && (bank.token & final_seq) == final_seq) {
            // PTO-SPEC #426 (7573753b): releasing the final unacknowledged
            // claim token returns EXHAUSTED and retains the snapshot.
            bank.rx = 11;
        } else {
            bank.owned = false;
            bank.consumed = false;
            bank.rx = 1;
        }
        break;
    default: assert(false);
    }
}

#define LINX_MSGB_NATIVE_H
#include <common/pto_message.hpp>

template<size_t N> struct Packet { unsigned char bytes[N]; };

enum class TaskKind : uint32_t {
    Start = 1,
    Stop = 2
};

struct StartTask {
    static constexpr TaskKind kMsgTag = TaskKind::Start;
    TaskKind tag = kMsgTag;
    uint32_t job_id = 0;
    uint64_t address = 0;
};

struct StopTask {
    static constexpr uint32_t kMsgTag = 2;
    uint32_t tag = kMsgTag;
    uint32_t reason = 0;
    uint64_t timestamp = 0;
};

struct QueryTask {
    static constexpr uint32_t kMsgTag = 3;
    uint32_t tag = kMsgTag;
    uint32_t slot = 0;
    uint64_t cookie = 0;
};

struct ShortAck {
    static constexpr uint8_t kMsgTag = 1;
    uint8_t tag = kMsgTag;
    uint8_t status = 0;
};

static_assert(sizeof(StartTask) == 16 && sizeof(StopTask) == 16 &&
              sizeof(QueryTask) == 16 && sizeof(ShortAck) == 2,
              "expected payload sizes");
static_assert(pto::VerifyMessageTags<StartTask, StopTask, QueryTask, ShortAck>());

struct RoundNotice {
    uint32_t tag;
    uint32_t round;
    uint64_t value;
};

template<size_t N> void roundtrip() {
    bank = Mailbox{};
    bank.staging.fill(UINT64_MAX);
    Packet<N> in{}, out{};
    for (size_t i = 0; i < N; ++i)
        in.bytes[i] = static_cast<unsigned char>(0xaa ^ i);
    assert(pto::PTOSendMessage(endpoint, in) == LINX_MSGB_OK);
    assert((bank.control >> 32) == (N + 7) / 8);
    for (size_t i = 0; i < ((N + 7) / 8) * 8; ++i) {
        unsigned char wire = static_cast<unsigned char>(bank.payload.at(i / 8) >> (8 * (i % 8)));
        assert(wire == (i < N ? in.bytes[i] : 0));
    }
    assert(pto::PTORecvMessage(out) == LINX_MSGB_OK);
    for (size_t i = 0; i < N; ++i) assert(out.bytes[i] == in.bytes[i]);
    assert(bank.ack_attempts == 1 && bank.releases == 1 && !bank.queued && !bank.owned);
}

void mismatch_and_retry() {
    bank = Mailbox{};
    Packet<9> input{{7}}, correct{};
    Packet<1> wrong{{42}};
    assert(pto::PTOSendMessage(endpoint, input) == LINX_MSGB_OK);
    assert(pto::PTOSendMessage(endpoint, wrong) == LINX_MSGB_BUSY);
    assert(pto::PTORecvMessage(wrong) == LINX_MSGB_BAD_COMMAND);
    assert(wrong.bytes[0] == 42 && bank.ack_attempts == 0 && bank.releases == 1);
    assert(bank.queued && !bank.owned);
    assert(pto::PTORecvMessage(correct) == LINX_MSGB_OK && correct.bytes[0] == 7);
    assert(pto::PTORecvMessage(wrong) == LINX_MSGB_EMPTY && wrong.bytes[0] == 42);
}

void recover_faults() {
    for (bool fail_ack : {false, true}) {
        bank = Mailbox{};
        Packet<1> input{{7}}, output{{42}};
        assert(pto::PTOSendMessage(endpoint, input) == LINX_MSGB_OK);
        if (fail_ack) bank.ack_error = 10; // NOT_READ
        else bank.release_error = 7;     // TOKEN_MISMATCH
        assert(pto::PTORecvMessage(output) ==
               (fail_ack ? LINX_MSGB_NOT_READ : LINX_MSGB_TOKEN_MISMATCH));
        assert(output.bytes[0] == 42 && bank.owned);
        assert(bank.queued == fail_ack && bank.releases == (fail_ack ? 0u : 1u));

        // Another typed receive must not steal the outstanding snapshot.
        assert(pto::PTORecvMessage(output) == LINX_MSGB_BUSY && output.bytes[0] == 42);
        linx_msgb_message saved{};
        assert(linx_msgb_read_claim(&saved) == LINX_MSGB_OK);
        assert(static_cast<bool>(saved.acked) == !fail_ack && saved.words[0] == 7);
        bank.ack_error = bank.release_error = 0;
        if (fail_ack) assert(linx_msgb_ack(saved.claim) == LINX_MSGB_OK);
        assert(linx_msgb_release(saved.claim) == LINX_MSGB_OK);
        assert(!bank.owned && !bank.queued);
    }
}

void final_claim_recovery() {
    // 1. Automatic recovery in PTORecvMessage when a matching reader arrives.
    bank = Mailbox{};
    bank.token = (UINT64_C(1) << 48) | (final_seq - 1);
    Packet<9> input{{19, 23}}, right{{99}};
    Packet<1> wrong1{{42}};
    Packet<17> wrong2{{77}};
    assert(pto::PTOSendMessage(endpoint, input) == LINX_MSGB_OK);
    assert(pto::PTORecvMessage(wrong1) == LINX_MSGB_EXHAUSTED);
    assert(wrong1.bytes[0] == 42 && bank.owned && bank.queued && !bank.consumed);
    assert(bank.ack_attempts == 0 && bank.releases == 1);

    // Still-mismatching typed reader continues to report EXHAUSTED without
    // losing the retained snapshot.
    assert(pto::PTORecvMessage(wrong2) == LINX_MSGB_EXHAUSTED);
    assert(wrong2.bytes[0] == 77 && bank.owned && bank.queued && !bank.consumed);

    // Matching typed reader adopts the retained unacknowledged final snapshot,
    // ACKs and releases it, and delivers the payload cleanly.
    assert(pto::PTORecvMessage(right) == LINX_MSGB_OK);
    assert(right.bytes[0] == 19 && right.bytes[1] == 23);
    assert(!bank.owned && !bank.queued && bank.ack_attempts == 1 && bank.releases == 2);

    // 2. An already-ACKed final-sequence snapshot must never be re-delivered.
    bank = Mailbox{};
    bank.token = (UINT64_C(1) << 48) | (final_seq - 1);
    Packet<1> single{{55}}, out{{88}};
    assert(pto::PTOSendMessage(endpoint, single) == LINX_MSGB_OK);
    bank.release_error = 7; // fail release after ACK on token 2^48 - 1
    assert(pto::PTORecvMessage(out) == LINX_MSGB_TOKEN_MISMATCH);
    assert(out.bytes[0] == 88 && bank.owned && bank.consumed && !bank.queued);
    assert(pto::PTORecvMessage(out) == LINX_MSGB_BUSY && out.bytes[0] == 88);
    bank.release_error = 0;
    linx_msgb_message saved{};
    assert(linx_msgb_read_claim(&saved) == LINX_MSGB_OK && saved.acked);
    assert(linx_msgb_release(saved.claim) == LINX_MSGB_OK && !bank.owned);
}

void tagged_multiplex_and_predicates() {
    bank = Mailbox{};
    StartTask bad_start{TaskKind::Stop, 10, 0x1000};
    assert(pto::PTOSendMessage(endpoint, bad_start) == LINX_MSGB_BAD_COMMAND);
    assert(!bank.queued && bank.sends == 0);

    // StopTask, StartTask, and QueryTask all occupy 2 words. Pre-ACK tag check
    // leaves StopTask queued when StartTask or QueryTask tries to receive.
    StopTask sent_stop{StopTask::kMsgTag, 7, 0xdeadbeefcafeULL};
    assert(pto::PTOSendMessage(endpoint, sent_stop) == LINX_MSGB_OK);

    StartTask got_start{TaskKind::Start, 99, 0xaaaa};
    QueryTask got_query{QueryTask::kMsgTag, 5, 0xbbbb};
    assert(pto::PTORecvMessage(got_start) == LINX_MSGB_BAD_COMMAND);
    assert(got_start.job_id == 99 && bank.ack_attempts == 0 && bank.releases == 1);
    assert(bank.queued && !bank.owned);

    assert(pto::PTORecvMessage(got_query) == LINX_MSGB_BAD_COMMAND);
    assert(got_query.cookie == 0xbbbb && bank.ack_attempts == 0 && bank.releases == 2);
    assert(bank.queued && !bank.owned);

    StopTask got_stop{};
    assert(pto::PTORecvMessage(got_stop) == LINX_MSGB_OK);
    assert(got_stop.reason == 7 && got_stop.timestamp == 0xdeadbeefcafeULL);
    assert(!bank.queued && !bank.owned && bank.ack_attempts == 1);

    // Same-word-count tag mismatch on the final claim sequence (2^48 - 1) also
    // recovers seamlessly when the matching tagged type arrives.
    bank = Mailbox{};
    bank.token = (UINT64_C(1) << 48) | (final_seq - 1);
    QueryTask sent_query{QueryTask::kMsgTag, 11, 0x123456789abcdef0ULL};
    assert(pto::PTOSendMessage(endpoint, sent_query) == LINX_MSGB_OK);
    assert(pto::PTORecvMessage(got_start) == LINX_MSGB_EXHAUSTED);
    assert(bank.owned && bank.queued && !bank.consumed);
    assert(pto::PTORecvMessage(got_query) == LINX_MSGB_OK);
    assert(got_query.slot == 11 && got_query.cookie == 0x123456789abcdef0ULL);
    assert(!bank.owned && !bank.queued);

    // Predicate filtering before ACK via overloaded PTORecvMessage(payload, pred),
    // and plain receive into a dynamic-tag envelope without extra boilerplate.
    bank = Mailbox{};
    RoundNotice notice{1, 5, 0x777}, rx_notice{0, 0, 0x111};
    assert(pto::PTOSendMessage(endpoint, notice) == LINX_MSGB_OK);
    assert(pto::PTORecvMessage(rx_notice, [](const RoundNotice &m) {
        return m.tag == 1 && m.round == 4;
    }) == LINX_MSGB_BAD_COMMAND);
    assert(rx_notice.value == 0x111 && bank.queued && !bank.owned && bank.ack_attempts == 0);
    assert(pto::PTORecvMessage(rx_notice, [](const RoundNotice &m) {
        return m.tag == 1 && m.round == 5;
    }) == LINX_MSGB_OK);
    assert(rx_notice.value == 0x777 && !bank.queued && !bank.owned && bank.ack_attempts == 1);

    RoundNotice plain_out{};
    assert(pto::PTOSendMessage(endpoint, RoundNotice{99, 2, 0xabcd}) == LINX_MSGB_OK);
    assert(pto::PTORecvMessage(plain_out) == LINX_MSGB_OK);
    assert(plain_out.tag == 99 && plain_out.round == 2 && plain_out.value == 0xabcd);
}

void wait_policies() {
    // 1. Active spin on EMPTY (both rvalue and lvalue MsgWaitPolicy): re-writes
    // CLAIM=1 each loop without BWE and never collides with the predicate overload.
    bank = Mailbox{};
    bank.on_claim = []() {
        if (bank.claims == 2) {
            bank.payload[0] = 0x42;
            bank.control = (UINT64_C(1) << 32) | endpoint;
            bank.queued = true;
        }
    };
    Packet<1> out{{0}};
    pto::MsgWaitPolicy spin_policy = pto::MsgWaitPolicy::Spin;
    assert(pto::PTORecvMessageWait(out, spin_policy) == LINX_MSGB_OK);
    assert(out.bytes[0] == 0x42 && bank.claims == 3 && bank.waits == 0);

    // 2. WaitEvent on EMPTY via overloaded PTORecvMessageWait(payload, pred):
    // issues BWE zero, handles a spurious wake by re-claiming, and receives on
    // the second wake. Also exercise the 3-arg (payload, pred, Spin) overload.
    bank = Mailbox{};
    bank.on_wait = []() {
        if (bank.waits == 2) {
            RoundNotice incoming{9, 3, 0xfeedfaceULL};
            __builtin_memcpy(bank.payload.data(), &incoming, sizeof(incoming));
            bank.control = (UINT64_C(2) << 32) | endpoint;
            bank.queued = true;
        }
    };
    RoundNotice rx{};
    assert(pto::PTORecvMessageWait(rx, [](const RoundNotice &m) {
        return m.tag == 9 && m.round == 3;
    }) == LINX_MSGB_OK);
    assert(rx.value == 0xfeedfaceULL && bank.waits == 2 && bank.claims == 3);

    bank = Mailbox{};
    bank.on_claim = []() {
        if (bank.claims == 1) {
            RoundNotice incoming{4, 8, 0x5566ULL};
            __builtin_memcpy(bank.payload.data(), &incoming, sizeof(incoming));
            bank.control = (UINT64_C(2) << 32) | endpoint;
            bank.queued = true;
        }
    };
    assert(pto::PTORecvMessageWait(rx, [](const RoundNotice &m) {
        return m.tag == 4 && m.round == 8;
    }, pto::MsgWaitPolicy::Spin) == LINX_MSGB_OK);
    assert(rx.value == 0x5566ULL && bank.waits == 0 && bank.claims == 2);

    // 3. Non-EMPTY errors (e.g., BAD_COMMAND) return immediately without hanging.
    bank = Mailbox{};
    StopTask stop{StopTask::kMsgTag, 1, 2};
    StartTask start{};
    assert(pto::PTOSendMessage(endpoint, stop) == LINX_MSGB_OK);
    assert(pto::PTORecvMessageWait(start) == LINX_MSGB_BAD_COMMAND);
    assert(bank.waits == 0 && bank.claims == 1 && bank.queued);

    // 4. PTOSendMessageWait spins through BUSY backpressure without BWE.
    bank = Mailbox{};
    bank.queued = true;
    bank.on_send = []() {
        if (bank.sends == 2)
            bank.queued = false;
    };
    Packet<1> in{{0x33}};
    assert(pto::PTOSendMessageWait(endpoint, in) == LINX_MSGB_OK);
    assert(bank.sends == 3 && bank.waits == 0 && bank.queued);

    linx_msgb_wait_event();
    assert(bank.waits == 1);
}

#if defined(BAD_NONTRIVIAL)
struct Rejected { ~Rejected() {} int value; };
#elif defined(BAD_OVERSIZE)
using Rejected = Packet<81>;
#elif defined(BAD_SCALAR)
using Rejected = uint32_t;
#elif defined(BAD_CONST_RECV)
using Rejected = const Packet<1>;
#elif defined(BAD_VOLATILE_RECV)
using Rejected = volatile Packet<1>;
#elif defined(BAD_TAG_NO_MEMBER)
struct Rejected { static constexpr uint32_t kMsgTag = 1; uint32_t value; };
#elif defined(BAD_TAG_TYPE_MISMATCH)
struct Rejected { static constexpr uint32_t kMsgTag = 0x100u; uint8_t tag; };
#elif defined(BAD_TAG_BOOL)
struct Rejected { static constexpr bool kMsgTag = true; bool tag; };
#elif defined(BAD_RECV_POLICY_ON_TRY)
using Rejected = Packet<1>;
#elif defined(BAD_VERIFY_UNBOUND_TAG)
struct UnboundTag { uint32_t tag; uint32_t data; uint64_t extra; };
#elif defined(BAD_VERIFY_DUPLICATE_TAG)
struct SignedAllOnes {
    static constexpr int32_t kMsgTag = -1;
    int32_t tag = kMsgTag;
    uint32_t pad = 0;
    uint64_t ts = 0;
};
struct UnsignedAllOnes {
    static constexpr uint32_t kMsgTag = 0xffffffffu;
    uint32_t tag = kMsgTag;
    uint32_t pad = 0;
    uint64_t ts = 0;
};
#elif defined(BAD_VERIFY_TAG_OFFSET)
struct ShiftedTag {
    static constexpr uint32_t kMsgTag = 9;
    uint32_t pad = 0;
    uint32_t tag = kMsgTag;
    uint64_t ts = 0;
};
#elif defined(BAD_VERIFY_TAG_WIDTH)
struct NarrowTag {
    static constexpr uint16_t kMsgTag = 9;
    uint16_t tag = kMsgTag;
    uint16_t pad0 = 0;
    uint32_t pad1 = 0;
    uint64_t ts = 0;
};
#endif

int main() {
#if defined(BAD_CONST_RECV) || defined(BAD_VOLATILE_RECV)
    Rejected out{};
    (void)pto::PTORecvMessage(out);
#elif defined(BAD_RECV_POLICY_ON_TRY)
    Rejected out{};
    (void)pto::PTORecvMessage(out, pto::MsgWaitPolicy::Spin);
#elif defined(BAD_VERIFY_UNBOUND_TAG)
    (void)pto::VerifyMessageTags<StartTask, UnboundTag>();
#elif defined(BAD_VERIFY_DUPLICATE_TAG)
    (void)pto::VerifyMessageTags<SignedAllOnes, UnsignedAllOnes>();
#elif defined(BAD_VERIFY_TAG_OFFSET)
    (void)pto::VerifyMessageTags<StartTask, ShiftedTag>();
#elif defined(BAD_VERIFY_TAG_WIDTH)
    (void)pto::VerifyMessageTags<StartTask, NarrowTag>();
#elif defined(BAD_NONTRIVIAL) || defined(BAD_OVERSIZE) || defined(BAD_SCALAR) || \
      defined(BAD_TAG_NO_MEMBER) || defined(BAD_TAG_TYPE_MISMATCH) || defined(BAD_TAG_BOOL)
    Rejected rejected{};
# if defined(TEST_RECV)
    (void)pto::PTORecvMessage(rejected);
# else
    (void)pto::PTOSendMessage(endpoint, rejected);
# endif
#else
    roundtrip<1>(); roundtrip<9>(); roundtrip<80>();
    mismatch_and_retry();
    recover_faults();
    final_claim_recovery();
    tagged_multiplex_and_predicates();
    wait_policies();
#endif
}
