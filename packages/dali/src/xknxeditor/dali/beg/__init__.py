"""Offline model of the B.E.G. DALI KNX gateway configuration app.

``blob`` reads and writes the configuration the app stores in the KNX project and its
``.dali`` device files, ``parameters`` gives the parameter set of a DALI device and
how its values show, ``editing`` changes a configuration, ``ets`` lists the KNX
application parameters that follow the device-number binding, ``frames`` and
``codecs`` encode and decode what the gateway sends and receives.
"""
