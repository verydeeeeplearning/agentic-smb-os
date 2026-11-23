if __package__:
    from ._runtime_compat import expose
else:
    from _runtime_compat import expose

expose(__name__, 'inventory_graph_worker')
