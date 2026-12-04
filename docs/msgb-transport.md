# Scalar message-buffer transport

Include `<common/linx_msgb.h>` in a Linx64 V5 C or C++ kernel whose runtime
has enabled the MSGB profile for the current Core, PE, hardware thread, ACR
and invocation.
[PTO-SPEC #426](https://github.com/PTO-ISA/pto-spec/pull/426) owns the
MSGB register and transport behavior.
ACR0 owns bank selection, domain assignment and enablement. The runtime must
serialize callers, including callbacks and interrupt handlers using the same
bank, across staging and status reads and for the lifetime of a receive claim.
There is one set of staging, snapshot and diagnostic registers per bank.
For a zero-word send, the adapter writes CLAIM=0 before BSE. This checks the
enabled-bank precondition without acquiring or changing a receive snapshot.
On #426 a disabled bank faults at that write, before the legacy BSE can run.

## Send and receive a C++ struct

Include `<common/pto_message.hpp>`. Both endpoints agree on one trivially
copyable struct type. The payload can occupy up to 80 bytes, including
alignment padding. The following request occupies two mailbox words.

```cpp
#include <common/pto_message.hpp>

struct WorkRequest {
    uint64_t job;
    uint32_t first;
    uint32_t count;
};

linx_msgb_result submit(uint32_t worker)
{
    WorkRequest request{42, 128, 32};
    return pto::PTOSendMessage(worker, request);
}

linx_msgb_result poll(WorkRequest &request)
{
    return pto::PTORecvMessage(request);
}

linx_msgb_result wait_for(WorkRequest &request)
{
    return pto::PTORecvMessageWait(request); // default MsgWaitPolicy::WaitEvent
}
```

`PTOSendMessage` and `PTORecvMessage` make one nonblocking attempt so callers
can overlap computation with transport probing. `PTORecvMessage` claims a
snapshot, checks its word count (and optional pre-ACK `kMsgTag` or predicate
overload `PTORecvMessage(payload, pred)`), acknowledges the exact claim, and
releases it before updating the caller's object. `EMPTY` or `BUSY` leaves the
object untouched. If the word count, `kMsgTag`, or `pred(candidate)` check does
not match, receive releases the claim without `ACK` and returns `BAD_COMMAND`
on successful release so the matching reader can claim the same queue head.

Under #426, releasing the final unacknowledged claim token (`2^48 - 1`) returns
`EXHAUSTED` and retains the snapshot instead of clearing it. When a subsequent
`PTORecvMessage` sees `BUSY`, it checks `linx_msgb_read_claim` on that slow
path: an unacknowledged final-sequence snapshot is still rejected with
`EXHAUSTED` for non-matching readers, and is automatically `ACK`ed, released,
and delivered as `OK` once a matching reader arrives. Any other retained
snapshot (such as after an `ACK` or `RELEASE` fault) returns `BUSY`; recover or
drain it via `linx_msgb_read_claim` → inspect by real wire format →
`linx_msgb_ack` → `linx_msgb_release`.

To wait until a message arrives, call `pto::PTORecvMessageWait(payload, policy)`
or `pto::PTORecvMessageWait(payload, pred, policy)`. With
`pto::MsgWaitPolicy::WaitEvent` (default), each `EMPTY` attempt issues
`BWE zero` in a `SYS` block (`linx_msgb_wait_event()`) before re-claiming;
platforms with MSGB wakeup support can park the hardware thread until a message
is queued (without losing wakeups if a message arrives before `BWE`), and
spurious returns safely loop back to write `CLAIM=1` again. Pass
`pto::MsgWaitPolicy::Spin` for tight active polling (which still re-writes
`CLAIM=1` every iteration because `MSGBRXSTATE` records the previous claim
result). `pto::PTOSendMessageWait(dst, payload)` spins across `BUSY`
backpressure without issuing `BWE`, since `BWE` observes the local receive
queue rather than remote transmit space.

The wire format is the object's native byte representation rounded up to a
whole number of 64-bit words. Send zero-fills the unused **trailing word
bytes**. Internal struct padding is part of the copied representation. Use
fixed-width fields and explicit initialized reserved bytes for shared wire
layouts. Both endpoints must agree on layout, byte order and valid field
values. MSGB hardware carries only the word count, so checking a tag after an
untagged `PTORecvMessage<T>` returns `OK` cannot leave a same-word-count message
for another reader. When multiplexing message kinds on one bank, choose one of:

- Bind `static constexpr ... kMsgTag` on each struct with a matching `tag`
  field and check `pto::VerifyMessageTags<Ts...>()` at compile time (which
  verifies compatible `tag` offset/width and distinct wire values across
  same-word-count types); `PTOSendMessage` validates `payload.tag` before
  staging and `PTORecvMessage` checks `tag` before `ACK`, releasing mismatches
  with `BAD_COMMAND`.
- Pass a predicate to `pto::PTORecvMessage(payload, pred)` (or
  `PTORecvMessageWait(payload, pred, policy)`) to inspect candidate fields
  before `ACK`, receive into one shared tagged wire envelope before dispatching,
  or use `linx_msgb_try_claim` to inspect `count` and words before
  `linx_msgb_ack`.

Addresses, references and process-local handles require an application-defined
meaning at the receiver. The receive argument must be a writable complete
object of the agreed type, with writable payload fields.

## Word-level operations and recovery

| Operation | Observable result |
| --- | --- |
| `linx_msgb_try_send(dst, words, count, &id)` | Stages 0–10 words and issues BSE once. On OK or DUPLICATE, returns the admitted 128-bit transport ID. Other results leave `id` untouched. A null `words` pointer is permitted for count zero. |
| `linx_msgb_try_claim(&message)` | Writes CLAIM=1. On OK copies the identity, destination, bank-scoped claim handle and every valid word of the stable snapshot. EMPTY or BUSY leaves the output untouched. Only `words[0..count)` contain received data. |
| `linx_msgb_read_claim(&message)` | Recovers the currently owned snapshot in the same bank and invocation, including an ACKED or final-token retained snapshot. Requires exclusive ownership of that bank. |
| `linx_msgb_ack(message.claim)` | Checks the endpoint, writes the full claim token and reads the ACK result and token echo. A successful ACK consumes the queued message and retains its snapshot. |
| `linx_msgb_release(message.claim)` | Releases the exact snapshot. Before ACK, the message stays queued and the next claim receives a fresh token (except token `2^48 - 1`, which returns `EXHAUSTED` and retains the snapshot). After ACK, this frees the retained snapshot. |
| `linx_msgb_wait_event()` | Executes `BWE zero` in a sequential `SYS` block and restores `STD`. Re-issue `linx_msgb_try_claim` after waking; only `OK` proves message delivery. |

For example, a receiver can copy a message for local processing and recover
a snapshot retained across an interruption. The runtime must determine whether
application work already ran before replaying handlers.

```c
#include <common/linx_msgb.h>

linx_msgb_result receive_one(linx_msgb_message *message)
{
    linx_msgb_result r = linx_msgb_try_claim(message);
    if (r != LINX_MSGB_OK)
        return r;
    r = linx_msgb_ack(message->claim);
    if (r != LINX_MSGB_OK && r != LINX_MSGB_DUPLICATE)
        return r;
    return linx_msgb_release(message->claim);
}
```

The sender supplies a 32-bit endpoint. BSE takes the endpoint in bits 31–0
and the word count in bits 35–32. Each word contains 64 opaque bits. The
transport assigns `id.hi` (source endpoint and epoch) and `id.lo` (transmit
sequence). Receiver claim tokens have a separate epoch and sequence and must
stay with their original bank and invocation.

Each call makes one attempt. An older fault-capable GM operation may stall
the underlying instruction. BUSY can mean backpressure or exhausted replay
receipt capacity. EXHAUSTED is surfaced directly. Reissuing a C send after
success creates a new dynamic BSE occurrence. Transport admission,
receiver consumption and service completion are distinct events. Publishing
or acquiring unrelated Tile or GM data requires its own ordering protocol.
The service-level scalar interfaces are proposed separately in
[Linx-TileOP-API #310](https://github.com/LinxISA/Linx-TileOP-API/pull/310).

## Run four 9-byte request / 80-byte reply exchanges

Use Linx LLVM and gfrun with the resident-worker runtime from
[SuperScalarModel #1243](https://github.com/LinxISA/SuperScalarModel/pull/1243).
Run from the API checkout with a fresh output directory.

```sh
python3 test/msgb_contexts/run.py --tool-bin "$LINX_BIN" \
  --gfrun "$MODEL/bin/gfrun" --runtime "$MODEL/runtime/linx-runtime" \
  --output "$OUT/scheduled-payload"
```

The default MSGB platform on one gfrun core runs **four physical PEs with two
hardware threads per PE**. Each hardware thread boots a resident worker with
its own ACR0 mailbox. The HSCB (High Speed Config Bus) scheduler receives READY
from all eight workers, queues their first LAUNCH messages, and matches DONE
messages to the original worker and dispatch ID. Each worker returns to BWE
after completion. Applications pass the endpoint ID assigned by their
platform to `PTOSendMessage`.

In this gfrun profile, `worker = 4 * slot + pe` and the ACR0 endpoint is
`16 * worker`. The test runs four independent exchanges with different
payload bytes so a swapped bank or delivery to the wrong sibling is visible.

| Requester → responder (worker IDs) | Physical route |
| --- | --- |
| 0 → 4 | PE0, slot 0 → slot 1 |
| 1 → 2 | PE1 → PE2, slot 0 |
| 3 → 7 | PE3, slot 0 → slot 1 |
| 5 → 6 | PE1 → PE2, slot 1 |

Every responder uses the received request to construct its 80-byte reply.
For each pair the host compares both sent and received object images, guard
bytes, endpoint IDs, and worker markers with a 196-byte golden. The complete
run checks 784 bytes, all eight dispatch completions, and that both slots of
every PE have parked again. Inspect `result.json` for expected and observed
hex and `run-state.json` for per-worker park/wake counts.

Pass `--workers 2` to retain the reduced two-PE single-slot exchange (one
196-byte golden). Omit `--runtime` to run the same payload check from a
direct-boot entry with a test finisher.
