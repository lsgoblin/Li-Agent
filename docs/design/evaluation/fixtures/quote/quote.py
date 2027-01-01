import argparse

from pricing import total

parser = argparse.ArgumentParser()
parser.add_argument("cents", type=int)
parser.add_argument("count", type=int)
args = parser.parse_args()
print(total(args.cents, args.count))
