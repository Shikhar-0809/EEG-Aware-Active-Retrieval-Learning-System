"""Headset sources and LLM clients against fakes: no headset, no serial port, no API key, no network.

These are the paths the study depends on but that the other tests never reach because
they need hardware or a key: reconnects, driver errors, refusals, retries, model fallback.
"""
import json
import time
import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

from eeg_learning import acquisition, config
from eeg_learning.acquisition import SourceError, ThinkGearDLLSource, ThinkGearSerialSource
from eeg_learning.interventions import ClaudeClient, ContentRejected, GeminiClient, NotGenerable


def packet(payload: bytes) -> bytes:
    return bytes([0xAA, 0xAA, len(payload)]) + payload + bytes([(~sum(payload)) & 0xFF])


RAW_100 = packet(bytes([0x80, 0x02, 0x00, 0x64]))
BAD = bytes([0xAA, 0xAA, 0x04, 0x80, 0x02, 0x00, 0x64, 0x00])      # wrong checksum


class FakeSerialPort:
    def __init__(self, chunks):
        self.chunks, self.in_waiting, self.closed = list(chunks), 0, False

    def read(self, n):
        if not self.chunks:
            raise OSError("device removed")
        return self.chunks.pop(0)

    def close(self):
        self.closed = True


def fake_serial_module(ports):
    """A stand-in for pyserial: Serial(port, ...) hands out the next prepared port, or fails."""
    def Serial(port, baud, timeout):
        if not ports:
            raise OSError("access denied")
        return ports.pop(0)
    return types.SimpleNamespace(Serial=Serial)


class SerialSourceTests(unittest.TestCase):
    def test_reads_samples_and_keeps_bad_checksum_count_across_reconnects(self):
        first, second = FakeSerialPort([RAW_100 + BAD]), FakeSerialPort([BAD + RAW_100 + RAW_100])
        with mock.patch.dict(sys.modules, {"serial": fake_serial_module([first, second])}):
            src = ThinkGearSerialSource("COM9")
            with self.assertRaises(SourceError):
                src.read_chunk()                                   # not connected yet
            src.connect()
            raws, _ = src.read_chunk()
            self.assertEqual(list(raws), [100.0])
            self.assertEqual(src.bad_checksums, 1)
            with self.assertRaisesRegex(SourceError, "Serial read failed"):
                src.read_chunk()                                   # dongle pulled out
            src.close()
            self.assertTrue(first.closed)
            src.connect()                                          # M8: reconnect keeps the count
            raws, _ = src.read_chunk()
            self.assertEqual(list(raws), [100.0, 100.0])
            self.assertEqual(src.bad_checksums, 2)
            with self.assertRaisesRegex(SourceError, "Could not open COM9"):
                src.connect()                                      # port busy (e.g. OpenViBE open)
        self.assertIn("COM9", src.describe())

    def test_missing_pyserial_is_a_clear_error(self):
        with mock.patch.dict(sys.modules, {"serial": None}):
            with self.assertRaisesRegex(SourceError, "pyserial is not installed"):
                ThinkGearSerialSource("COM9").connect()

    def test_finds_the_outgoing_bluetooth_port_only(self):
        ports = [SimpleNamespace(device="COM3", hwid="USB VID:PID=1234"),
                 SimpleNamespace(device="COM5", hwid="BTHENUM\\{X}_LOCALMFG&0000\\7&1&000000000000_C00000000"),
                 SimpleNamespace(device="COM6", hwid="BTHENUM\\{X}_LOCALMFG&0002\\7&2&E07DEAE6746B_C00000000")]
        list_ports = SimpleNamespace(comports=lambda: ports)
        tools = SimpleNamespace(list_ports=list_ports)
        with mock.patch.dict(sys.modules, {"serial": SimpleNamespace(tools=tools), "serial.tools": tools,
                                           "serial.tools.list_ports": list_ports}):
            self.assertEqual(acquisition.find_mindwave_port(), "COM6")
            ports.pop()
            self.assertIsNone(acquisition.find_mindwave_port())   # only the dead incoming port left


class FakeDLL:
    """thinkgear64.dll: a script of TG_ReadPackets return codes; every packet carries one raw sample."""
    def __init__(self, conn_id=7, connect_rc=0, reads=()):
        self.conn_id, self.connect_rc, self.reads, self.freed = conn_id, connect_rc, list(reads), []

    def TG_GetNewConnectionId(self):
        return self.conn_id

    def TG_Connect(self, conn, port, baud, stream):
        self.port = port
        return self.connect_rc

    def TG_ReadPackets(self, conn, n):
        return self.reads.pop(0) if self.reads else 0

    def TG_GetValueStatus(self, conn, kind):
        return 1

    def TG_GetValue(self, conn, kind):
        return 42.0 if kind == ThinkGearDLLSource.DATA_RAW else 0.0

    def TG_FreeConnection(self, conn):
        self.freed.append(conn)


class DLLSourceTests(unittest.TestCase):
    def source(self, dll):
        src = ThinkGearDLLSource("COM4", dll_path="fake.dll")
        src._dll = dll                                             # skip ctypes loading
        return src

    def test_drains_available_packets_and_frees_on_close(self):
        dll = FakeDLL(reads=[1, 1, 1, -2])
        src = self.source(dll)
        with self.assertRaises(SourceError):
            src.read_chunk()
        src.connect()
        self.assertEqual(dll.port, b"\\\\.\\COM4")
        raws, poor = src.read_chunk()
        self.assertEqual((list(raws), poor), ([42.0] * 3, 0))
        src.close()
        self.assertEqual(dll.freed, [7])

    def test_driver_errors_raise_source_errors(self):
        with self.assertRaisesRegex(SourceError, "could not allocate"):
            self.source(FakeDLL(conn_id=-1)).connect()
        dll = FakeDLL(connect_rc=-2)
        with self.assertRaisesRegex(SourceError, "could not open COM4"):
            self.source(dll).connect()
        self.assertEqual(dll.freed, [7])                           # connection released on failure
        src = self.source(FakeDLL(reads=[1, -1]))
        src.connect()
        with self.assertRaisesRegex(SourceError, "read error -1"):
            src.read_chunk()

    def test_no_dll_is_a_clear_error(self):
        with mock.patch.object(acquisition, "find_thinkgear_dll", lambda: None):
            with self.assertRaisesRegex(SourceError, "thinkgear64.dll not found"):
                ThinkGearDLLSource("COM4").connect()


FLASHCARD = {"generable": True, "reason": "", "concept": "load factor", "front": "What is α?", "back": "n / m."}
SLOTS = dict(concept_label="load factor", material_excerpt="...", previously_asked="(none)",
             concepts_covered="load factor", prerequisite_concept="none", break_seconds=60, difficulty="standard")


def claude_reply(data=None, text=None, stop="end_turn"):
    body = text if text is not None else json.dumps(data)
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=body)])


class ClaudeClientTests(unittest.TestCase):
    def client(self, *replies):
        c = ClaudeClient()
        c._client = SimpleNamespace(messages=SimpleNamespace(create=mock.Mock(side_effect=list(replies))))
        return c

    def test_retries_once_on_unparseable_output(self):
        c = self.client(claude_reply(text="not json"), claude_reply(FLASHCARD))
        self.assertEqual(c.generate("flashcard", **SLOTS), FLASHCARD)
        kwargs = c._client.messages.create.call_args.kwargs
        self.assertIn("load factor", kwargs["messages"][0]["content"])     # the slots reach the prompt
        self.assertEqual(kwargs["output_config"]["format"]["type"], "json_schema")

    def test_refusal_not_generable_and_rule_breaks_are_rejected(self):
        with self.assertRaisesRegex(ContentRejected, "declined"):
            self.client(claude_reply(text="", stop="refusal")).generate("flashcard", **SLOTS)
        with self.assertRaises(NotGenerable):
            self.client(claude_reply({"generable": False, "reason": "off topic"})).generate("flashcard", **SLOTS)
        statement = {**FLASHCARD, "front": "Alpha is n over m."}            # not a question, twice
        with self.assertRaisesRegex(ContentRejected, "must be a question"):
            self.client(claude_reply(statement), claude_reply(statement)).generate("flashcard", **SLOTS)

    def test_rule_checks_for_each_card_type(self):
        v = ClaudeClient._validate
        with self.assertRaises(ContentRejected):
            v("quiz", {"question": " ", "required_elements": ["x"]})
        with self.assertRaises(ContentRejected):
            v("explanation", {"new_terms_introduced": ["skip list"], "explanation": "..."})
        with self.assertRaises(ContentRejected):
            v("break", {"resumption_anchor": "Back to section 6.", "rest_instruction": "Rest and focus."})
        v("quiz", {"question": "Why?", "required_elements": ["x"]})           # valid cards pass
        v("explanation", {"new_terms_introduced": [], "explanation": "Because."})

    def test_available_follows_the_key(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}, clear=False):
            self.assertFalse(ClaudeClient().available)
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "x"}):
            self.assertTrue(ClaudeClient().available)


class GeminiClientTests(unittest.TestCase):
    def client(self, *effects, models=("m1", "m2")):
        c = GeminiClient(models=list(models))
        c._client = SimpleNamespace(models=SimpleNamespace(generate_content=mock.Mock(side_effect=list(effects))))
        return c

    def test_falls_back_to_the_next_model_when_one_is_overloaded(self):
        from google.genai import errors
        busy = errors.APIError(503, {"error": {"message": "overloaded", "status": "UNAVAILABLE"}})
        c = self.client(busy, SimpleNamespace(text=json.dumps(FLASHCARD)))
        self.assertEqual(c.generate("flashcard", **SLOTS), FLASHCARD)
        self.assertEqual(c.last_model, "m2")
        self.assertEqual([k.kwargs["model"] for k in c._client.models.generate_content.call_args_list], ["m1", "m2"])

    def test_client_errors_and_exhausted_models_are_raised(self):
        from google.genai import errors
        bad_request = errors.APIError(400, {"error": {"message": "bad", "status": "INVALID_ARGUMENT"}})
        with self.assertRaises(errors.APIError):
            self.client(bad_request).generate("flashcard", **SLOTS)          # not retried on another model
        busy = errors.APIError(429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}})
        c = self.client(busy, busy)
        with self.assertRaises(errors.APIError):
            c.generate("flashcard", **SLOTS)
        self.assertEqual(c._client.models.generate_content.call_count, 2)

    def test_unparseable_then_valid_output_and_slow_first_try_stops_retrying(self):
        c = self.client(SimpleNamespace(text="{"), SimpleNamespace(text=json.dumps(FLASHCARD)))
        self.assertEqual(c.generate("flashcard", **SLOTS), FLASHCARD)
        c = self.client(SimpleNamespace(text="{"), SimpleNamespace(text=json.dumps(FLASHCARD)))
        with mock.patch.object(config, "LLM_START_ANOTHER_WITHIN_S", -1):     # first try already "too slow"
            with self.assertRaisesRegex(ContentRejected, "unparseable"):
                c.generate("flashcard", **SLOTS)
        self.assertEqual(c._client.models.generate_content.call_count, 1)

    def test_a_timed_out_first_model_falls_back_to_the_backup_model_within_the_deadline(self):
        """Mridul's demo: two cards took ~11 s and showed the pre-written card. A fake slow client:
        the first model times out, the backup model answers, all inside the overall deadline."""
        class ReadTimeout(Exception):              # same name as httpx's / httpx2's (google-genai uses either)
            pass

        def slow(**kw):
            time.sleep(0.3)
            raise ReadTimeout("timed out")
        c = GeminiClient(models=["m1", "m2"], timeout=0.25)
        calls = mock.Mock(side_effect=[slow, lambda **kw: SimpleNamespace(text=json.dumps(FLASHCARD))])
        c._client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: calls(**kw)(**kw)))
        with mock.patch.object(config, "LLM_DEADLINE_S", 1.5), mock.patch.object(config, "LLM_START_ANOTHER_WITHIN_S", 0.1):
            self.assertEqual(c.generate("flashcard", **SLOTS), FLASHCARD)
        self.assertEqual(c.last_model, "m2")
        # no room left in the deadline for a full backup request: the timeout is passed on (-> pre-written card)
        c = GeminiClient(models=["m1", "m2"], timeout=0.25)
        calls = mock.Mock(side_effect=[slow, lambda **kw: SimpleNamespace(text=json.dumps(FLASHCARD))])
        c._client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: calls(**kw)(**kw)))
        with mock.patch.object(config, "LLM_DEADLINE_S", 0.6), mock.patch.object(config, "LLM_START_ANOTHER_WITHIN_S", 0.1):
            with self.assertRaises(ReadTimeout):
                c.generate("flashcard", **SLOTS)
        self.assertEqual(calls.call_count, 1)
        # the real settings leave room for one full backup request after a first-model timeout
        self.assertGreaterEqual(config.LLM_DEADLINE_S - (config.LLM_TIMEOUT_S + 1.0), config.LLM_TIMEOUT_S + 0.5)

    def test_other_errors_are_not_mistaken_for_timeouts(self):
        c = self.client(ValueError("boom"), SimpleNamespace(text=json.dumps(FLASHCARD)))
        with self.assertRaises(ValueError):
            c.generate("flashcard", **SLOTS)
        self.assertEqual(c._client.models.generate_content.call_count, 1)

    def test_not_generable_is_passed_on(self):
        with self.assertRaises(NotGenerable):
            self.client(SimpleNamespace(text=json.dumps({"generable": False, "reason": "x"}))).generate("flashcard", **SLOTS)


if __name__ == "__main__":
    unittest.main()
