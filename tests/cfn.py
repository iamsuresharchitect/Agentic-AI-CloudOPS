"""YAML loader tolerant of CloudFormation short-form intrinsics (!Ref, !Sub, ...)."""
import yaml


class CfnLoader(yaml.SafeLoader):
    pass


def _construct(tag):
    def f(loader, node):
        if isinstance(node, yaml.ScalarNode):
            v = loader.construct_scalar(node)
        elif isinstance(node, yaml.SequenceNode):
            v = loader.construct_sequence(node, deep=True)
        else:
            v = loader.construct_mapping(node, deep=True)
        key = "Ref" if tag == "Ref" else f"Fn::{tag}"
        return {key: v}
    return f


for _t in ("Ref", "Sub", "GetAtt", "Join", "If", "Equals", "Not", "Select", "Split", "FindInMap", "ImportValue"):
    CfnLoader.add_constructor(f"!{_t}", _construct(_t))


def load(path):
    with open(path, encoding="utf-8") as fh:
        return yaml.load(fh, Loader=CfnLoader)
