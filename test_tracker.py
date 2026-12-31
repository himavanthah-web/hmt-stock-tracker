import unittest
from tracker import compare, parse_catalog
def product(available=True):
    return {"name":"EXAMPLE WATCH","price":"1000","url":"https://www.hmtwatches.in/product-1-example","available":available}
def fresh(): return {"products":{},"pending":{},"attempted":{}}
def card(id, available):
    attr = 'Add to Cart' if available else 'Notify Me'
    return f'<div class="bc_p_item"><a class="bc_p_name" href="/product-{id}-example-watch">Example</a><p>RS. 1000</p><div data-original-title="{attr}"></div></div>'
class TrackerTests(unittest.TestCase):
    def test_baseline(self):
        state=compare(fresh(),{"1":product(),"2":product()},"time")
        self.assertFalse(state["pending"])
    def test_restock(self):
        s=compare(fresh(),{"1":product(False)},"time")
        compare(s,{"1":product()},"time")
        self.assertEqual(s["pending"]["1"]["event"],"Back in stock")
        s["pending"].clear()
        compare(s,{"1":product()},"time")
        self.assertFalse(s["pending"])
    def test_new(self):
        s=compare(fresh(),{"1":product()},"time")
        compare(s,{"1":product(),"2":product()},"time")
        self.assertEqual(s["pending"]["2"]["event"],"Newly listed in stock")
    def test_disappeared(self):
        s=compare(fresh(),{"1":product()},"time")
        compare(s,{},"time")
        compare(s,{"1":product()},"time")
        self.assertFalse(s["pending"])
    def test_cancel_pending(self):
        s=compare(fresh(),{"1":product(False)},"time")
        compare(s,{"1":product()},"time")
        compare(s,{"1":product(False)},"time")
        self.assertFalse(s["pending"])
    def test_catalog(self):
        w,more=parse_catalog(card(1,True)+card(2,False)+'<a id="loadMoreBtnData">Load More</a>')
        self.assertTrue(w["1"]["available"]); self.assertFalse(w["2"]["available"]); self.assertTrue(more)
    def test_fail_closed(self):
        with self.assertRaises(ValueError): parse_catalog('<div class="bc_p_item">broken</div>')
if __name__ == "__main__": unittest.main()
