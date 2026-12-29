# -*- coding: utf-8 -*-
from .qcc import QccAdapter
from .tyc import TycAdapter

ADAPTERS = {"qcc": QccAdapter, "tyc": TycAdapter}

__all__ = ["QccAdapter", "TycAdapter", "ADAPTERS"]