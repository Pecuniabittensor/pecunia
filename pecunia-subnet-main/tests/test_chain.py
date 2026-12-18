"""Tests for BittensorChain against a stand-in for the bittensor 11 SDK (which has no Windows build)."""
import sys
from types import SimpleNamespace

import pytest

from pecunia.chain import BittensorChain, Commitment, Neuron, fixed_price


class Metagraph:
    def __init__(self, neurons, owner_hotkey):
        self.neurons, self.owner_hotkey = neurons, owner_hotkey

    def by_hotkey(self, hotkey):
        return next((n for n in self.neurons if n.hotkey == hotkey), None)


def neuron(uid, hotkey, commitment=None):
    return SimpleNamespace(uid=uid, hotkey=hotkey, total_stake=SimpleNamespace(amount=1.5), validator_permit=False,
                           block_at_registration=5, commitment=commitment, coldkey=f"{hotkey}-cold",
                           last_update=40)


def connected(metagraph, since=None, limit=100, hotkey="me", rows=None) -> BittensorChain:
    """A BittensorChain whose SDK serves `metagraph`, with `since` blocks since this hotkey last set weights, and the
    weight rows `rows` ({uid: [(target, u16)]}) in storage."""
    async def get_metagraph(netuid, commitments=True):
        return metagraph

    async def rate_limit(netuid):
        return limit

    async def blocks_since(netuid, uid):
        return since

    async def query(item, params, block=None):
        assert item == ("SubtensorModule", "Weights") and params[0] == 7   # mechanism 0: stored under the netuid
        return (rows or {}).get(params[1])

    client = SimpleNamespace(subnets=SimpleNamespace(metagraph=get_metagraph), query=query,
                             hyperparameters=SimpleNamespace(weights_rate_limit=rate_limit),
                             epochs=SimpleNamespace(blocks_since_last_update=blocks_since))

    class Subtensor:
        def __init__(self, network):
            pass

        async def __aenter__(self):
            return client

        async def __aexit__(self, *exc):
            return False

    chain = object.__new__(BittensorChain)  # skips opening a wallet
    chain.bt, chain.network, chain.netuid, chain.hotkey = SimpleNamespace(Subtensor=Subtensor), "test", 7, hotkey
    chain._metagraph, chain._fetched = None, 0.0
    return chain


def test_a_wallet_without_a_public_hotkey_file(monkeypatch):
    class Wallet:
        hotkey = SimpleNamespace(ss58_address="5Legacy")

        def __init__(self, name, hotkey, path):
            pass

        @property
        def hotkeypub(self):
            raise FileNotFoundError("hotkeys/defaultpub.txt")

    monkeypatch.setitem(sys.modules, "bittensor", SimpleNamespace(Wallet=Wallet))
    assert BittensorChain("test", 7, "miner", "default", "~/.bittensor/wallets").hotkey == "5Legacy"


def test_neurons_and_commitments():
    chain = connected(Metagraph([neuron(0, "owner"), neuron(3, "me", SimpleNamespace(data="x", block=9))], "owner"))
    assert chain.neurons()[1] == Neuron(3, "me", 1.5, False, 5, "me-cold", 40)   # with the coldkey that owns the
    # hotkey and the block of its last weights
    assert chain.commitments() == [Commitment("me", "x", 9)]


def test_a_validators_weights_are_read_as_the_chain_stores_them():
    chain = connected(Metagraph([neuron(0, "owner")], "owner"), rows={0: [(2, 65535), [4, 100]]})
    assert chain.weight_row(0) == {2: 65535, 4: 100}
    assert chain.weight_row(1) == {}                                # no weights set


def test_the_owner_is_found_by_hotkey():
    assert connected(Metagraph([neuron(3, "me"), neuron(0, "owner")], "owner")).owner_uid() == 0
    assert connected(Metagraph([neuron(3, "me")], "owner")).owner_uid() is None  # the owner holds no uid


def test_the_weights_rate_limit():
    registered = Metagraph([neuron(0, "owner"), neuron(3, "me")], "owner")
    assert connected(registered, since=None).can_set_weights()  # never set weights
    assert not connected(registered, since=50).can_set_weights()
    assert connected(registered, since=150).can_set_weights()
    assert not connected(Metagraph([neuron(0, "owner")], "owner")).can_set_weights()  # this hotkey holds no uid


def test_an_endpoint_is_reached_instead_of_the_networks_default(monkeypatch):
    class Wallet:
        hotkeypub = SimpleNamespace(ss58_address="5Me")

        def __init__(self, name, hotkey, path):
            pass

    monkeypatch.setitem(sys.modules, "bittensor", SimpleNamespace(Wallet=Wallet))
    assert BittensorChain("finney", 7, "v", "default", "~", "ws://node:9944").network == "ws://node:9944"
    assert BittensorChain("finney", 7, "v", "default", "~").network == "finney"


def test_the_weights_reach_the_sdk_exactly_as_mixed():
    """The SDK's set_weights alone turns the floats into the chain's u16 values, so validators that hand it the same
    floats set the same weights: none are scaled, rounded or reordered on the way."""
    from pecunia import VERSION_KEY, weekly
    sent = []
    chain = connected(Metagraph([neuron(3, "me")], "owner"))
    chain.wallet = object()
    chain.bt.set_weights = lambda netuid, weights, **kwargs: sent.append((netuid, weights, kwargs))
    mixed = weekly.mix({2: 0.2495, 4: 0.05, 7: 0.0249, 9: 0.6756}, {9: 1.0}, 0.8)
    chain.set_weights(mixed)
    [(netuid, weights, kwargs)] = sent
    assert (netuid, kwargs["version_key"]) == (7, VERSION_KEY)
    assert weights == mixed and list(weights.items()) == list(mixed.items())
    assert all(type(w) is float for w in weights.values())
    import json
    from pecunia import signer   # through the signer, as JSON: the same floats arrive
    assert signer.checked_weights(json.loads(json.dumps({str(u): w for u, w in mixed.items()}))) == mixed


def test_the_reason_weights_cannot_be_set_is_logged(caplog):
    with caplog.at_level("INFO", logger="pecunia.chain"):
        connected(Metagraph([neuron(0, "owner")], "owner")).can_set_weights()
        connected(Metagraph([neuron(3, "me")], "owner"), since=40).can_set_weights()
    assert "holds no uid" in caplog.text and "again in 60 blocks" in caplog.text


# --- the clock -------------------------------------------------------------------------------------------------

def test_the_fake_chain_keeps_a_clock(tmp_path):
    from pecunia.chain import FakeChain
    chain = FakeChain(tmp_path / "chain.json", hotkey="alice")
    chain.data.update(block=200, genesis=1_000_000)
    chain.save()
    chain = FakeChain(tmp_path / "chain.json", hotkey="alice")
    assert (chain.time(), chain.timestamp(100)) == (1_000_000 + 200 * 12, 1_000_000 + 100 * 12)
    assert chain.block_at(1_000_000 + 150 * 12 + 11) == 150 and chain.block_at(1_000_000 + 151 * 12) == 151
    assert chain.block_at(10 ** 12) == 200 and chain.block_at(0) == 0  # never past the head, never below zero


def with_blocks(stamps: dict) -> BittensorChain:
    """A BittensorChain whose SDK knows these block timestamps (block -> unix seconds)."""
    from datetime import datetime, timezone
    asked = []

    async def timestamp(block=None):
        block = max(stamps) if block is None else block
        asked.append(block)
        return datetime.fromtimestamp(stamps[block], timezone.utc)

    async def head():
        return max(stamps)

    client = SimpleNamespace(timestamp=timestamp, block=head)

    class Subtensor:
        def __init__(self, network):
            pass

        async def __aenter__(self):
            return client

        async def __aexit__(self, *exc):
            return False

    chain = object.__new__(BittensorChain)
    chain.bt, chain.network, chain.netuid, chain.hotkey = SimpleNamespace(Subtensor=Subtensor), "test", 7, "me"
    chain._metagraph, chain._fetched, chain.asked = None, 0.0, asked
    return chain


def test_the_block_at_a_time_is_found_by_its_timestamp():
    stamps, clock = {}, 1_000_000
    for block in range(1, 3001):  # mostly 12 seconds apart, with a stall of ten minutes and some slow blocks
        clock += 600 if block == 1500 else 36 if block % 97 == 0 else 12
        stamps[block] = clock
    chain = with_blocks(stamps)
    assert chain.time() == stamps[3000] and chain.timestamp(1234) == stamps[1234]
    for wanted in (1, 2, 700, 1499, 1500, 1501, 2999, 3000):
        assert chain.block_at(stamps[wanted]) == wanted            # exactly on a block
        assert chain.block_at(stamps[wanted] + 5) == wanted        # between two blocks: the earlier one
    assert chain.block_at(stamps[1500] - 1) == 1499                # inside the stall
    assert chain.block_at(stamps[3000] + 10 ** 6) == 3000          # a time still ahead: the head
    chain.asked.clear()
    chain.block_at(stamps[40])
    assert len(chain.asked) < 40                                   # a search, not a walk through every block
    import pytest
    with pytest.raises(RuntimeError, match="as old as"):
        chain.block_at(stamps[1] - 1)


@pytest.mark.parametrize("config, price", [
    ({"enabled": True, "burn": 150, "min_burn": 150, "max_burn": 150}, 150),
    ({"enabled": True, "burn": 150, "minBurn": 150, "maxBurn": 150}, 150),
    ({"enabled": True, "burn": 0, "min_burn": 0, "max_burn": 0}, 0),
    # the chain charges the stored burn decayed and clamped to [min_burn, max_burn]: only an equal three is fixed
    ({"enabled": True, "burn": 150, "min_burn": 100, "max_burn": 200}, None),
    ({"enabled": True, "burn": 150, "min_burn": 100, "max_burn": 150}, None),     # decays to the minimum
    ({"enabled": True, "burn": 150, "min_burn": 150, "max_burn": 200}, None),     # may be bumped above the fee
    ({"enabled": True, "burn": 150, "min_burn": 149, "max_burn": 150}, None),
    ({"enabled": True, "burn": 100, "min_burn": 150, "max_burn": 150}, None),
    ({"enabled": True, "minBurn": 150, "maxBurn": 150}, None),                    # no current burn: not a known shape
    ({"enabled": True, "burn": 150, "max_burn": 150}, None),                      # no minimum
    ({"enabled": True, "burn": 150, "min_burn": 150}, None),                      # no maximum
    ({"enabled": True, "burn": 150}, None),
    ({"enabled": False, "burn": 150, "min_burn": 150, "max_burn": 150}, None),
    ({"burn": 150, "min_burn": 150, "max_burn": 150}, None),
    ({"enabled": 1, "burn": 150, "min_burn": 150, "max_burn": 150}, None),
    ({"enabled": True, "burn": "150", "min_burn": 150, "max_burn": 150}, None),
    ({"enabled": True, "burn": True, "min_burn": True, "max_burn": True}, None),
    ({"enabled": True, "burn": -1, "min_burn": -1, "max_burn": -1}, None),
    (None, None), ([], None), ("150", None),
])
def test_a_channels_price_is_read_only_where_it_is_fixed(config, price):
    assert fixed_price(config) == price


def test_the_price_of_a_channel_is_read_with_one_tuple_key():
    asked = []

    async def query(storage, params, block=None):
        asked.append((storage, params))
        return {"enabled": True, "burn": 150_000_000, "min_burn": 150_000_000, "max_burn": 150_000_000}

    chain = connected(Metagraph([], "owner"))
    client = SimpleNamespace(query=query)

    class Subtensor:
        def __init__(self, network):
            pass

        async def __aenter__(self):
            return client

        async def __aexit__(self, *exc):
            return False

    chain.bt = SimpleNamespace(Subtensor=Subtensor)
    assert chain.channel_price(1) == 150_000_000
    assert asked == [(("Commitments", "CommitBurnConfig"), [(7, 1)])]


def test_the_fake_chain_prices_a_channel_from_a_number_or_a_config(tmp_path):
    from pecunia.chain import FakeChain
    chain = FakeChain(tmp_path / "chain.json")
    fixed = {"enabled": True, "burn": 5, "min_burn": 5, "max_burn": 5}
    chain.data["prices"] = {"1": 5, "2": {**fixed, "enabled": False}, "3": None, "4": fixed,
                            "5": {**fixed, "min_burn": 3}}
    assert [chain.channel_price(c) for c in (1, 2, 3, 4, 5, 6)] == [5, None, None, 5, None, None]


def test_the_fake_chain_charges_what_the_chain_charges_not_the_stored_burn(tmp_path):
    """A config whose minimum is below its maximum is charged down to the minimum (the chain decays the stored burn
    and clamps it), and a channel without an enabled config is free."""
    from pecunia.chain import FakeChain
    chain = FakeChain(tmp_path / "chain.json")
    moving = {"enabled": True, "burn": 150, "min_burn": 50, "max_burn": 150}
    chain.data["prices"] = {"1": 150, "2": moving, "3": {**moving, "enabled": False}, "4": {**moving, "min_burn": 150},
                            "5": {**moving, "burn": 300, "min_burn": 200, "max_burn": 250}}
    assert [chain.charged(c) for c in (1, 2, 3, 4, 5, 6)] == [150, 50, 0, 150, 200, 0]
    chain.commit_paid("x", 2, 150)
    assert chain.data["paid"][0]["tao"] == 50
