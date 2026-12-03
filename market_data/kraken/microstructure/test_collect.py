from collections import defaultdict
from decimal import Decimal
import gzip
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .collect import Book, Sink, ValidationError, StorageLimit, parse, read_id, CHUNK_S
else:
    from collect import Book, Sink, ValidationError, StorageLimit, parse, read_id, CHUNK_S


def levels(text):
    return [{"price": Decimal(x.split("/")[0]), "qty": Decimal(x.split("/")[1])} for x in text.split()]


def example():
    return dict(asks=levels("45285.2/0.00100000 45286.4/1.54571953 45286.6/1.54571109 45289.6/1.54560911 45290.2/0.15890660 45291.8/1.54553491 45294.7/0.04454749 45296.1/0.35380000 45297.5/0.09945542 45299.5/0.18772827"),
      bids=levels("45283.5/0.10000000 45283.4/1.54582015 45282.1/0.10000000 45281.0/0.10000000 45280.3/1.54592586 45279.0/0.07990000 45277.6/0.03310103 45277.5/0.30000000 45277.3/1.54602737 45276.6/0.15445238"),
      checksum=3310070434)


class TestL2(unittest.TestCase):
    def test_authoritative_example(self):
        b=Book()
        x=b.commit("snapshot",example())
        self.assertEqual((x["bid"],x["ask"],x["ask_qty"],x["checksum"]),("45283.5","45285.2","0.00100000",3310070434))

    def test_requires_sync(self):
        with self.assertRaises(ValidationError):
            Book().commit("update",example())
        a=Book(); b=example()
        a.commit("snapshot",b)
        with self.assertRaises(ValidationError):
            a.commit("update",dict(asks=levels("45285.2/1.00000000"),checksum=b["checksum"]))

    def test_truncate_and_delete(self):
        a,b = Book(),Book()
        a.commit("snapshot",example())
        data=example()
        data["asks"].pop(0)
        data["asks"].append(levels("45310.0/0.20000000")[0])
        b.asks={row["price"]:row["qty"] for row in data["asks"]}
        b.bids={row["price"]:row["qty"] for row in data["bids"]}
        res=a.commit("update",dict(asks=levels("45285.2/0.00000000 45310.0/0.20000000 45312.0/0.20000000"),checksum=b.checksum()))
        self.assertEqual(res["ask"],"45286.4")
        self.assertEqual(len(a.asks),10)

    def test_decoder_preserves_decimal_precision(self):
        self.assertEqual(str(parse('{"a": 0.00000200}')["a"]),"0.00000200")
        self.assertEqual(read_id({'trade_id':10}),10)
        with self.assertRaises(ValidationError):
            read_id({'trade_id':True})

    def test_gzip_atomic_rotation(self):
        with tempfile.TemporaryDirectory() as d:
            s=Sink(d,0,10**6)
            s.append("one",1,2)
            s.append("two",(CHUNK_S+1)*10**9,3)
            self.assertEqual(len(list(Path(d).glob("*/*.partial"))),1)
            s.close()
            files=sorted(Path(d).glob("*/*.jsonl.gz"))
            self.assertEqual(len(files),2)
            results=[]
            for f in files:
                with gzip.open(f,"rt") as fp:
                    results.extend(json.loads(x) for x in fp)
            self.assertEqual([x["seq"] for x in results],[1,2])
            self.assertEqual([x["mono_ns"] for x in results],[2,3])
            self.assertEqual([x["kind"] for x in results],["one","two"])

    def test_quota_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(StorageLimit):
                Sink(d,10**100,1000)

if __name__=="__main__":
    unittest.main()
